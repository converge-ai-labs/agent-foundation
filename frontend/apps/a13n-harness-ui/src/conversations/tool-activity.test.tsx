// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { ToolActivity, ToolCall } from "./tool-call";
import {
  activitySummary,
  describeTool,
  savedToolGroups,
  stepKind,
  type ToolView,
} from "./tool-presentation";
import { SavedEntry } from "./transcript";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TransportContext } from "../transport/context";
import {
  projectDisplay,
  type DisplayContentTarget,
} from "./display-projection";
import { displayItem } from "./test-display-fixture";
import type { Schema, Transport } from "../transport/client";

afterEach(cleanup);
const completed = (name: string, input = {}): ToolView => ({
  id: name,
  name,
  input,
  result: { ok: true },
  inputComplete: true,
  stopped: true,
});

const storedRef = {
  id: "stored-preview",
  media_type: "application/json",
  size_bytes: 20_000,
  preview: "",
} satisfies Schema<"ContentRef">;

function savedTool(
  content: Schema<"Item">["content"],
  content_refs?: Schema<"Item">["content_refs"],
) {
  const page = projectDisplay(
    {
      continuation_id: "C0",
      completion_version: 0,
      position: { attempt: 0, sequence: 0 },
      items: [
        { ...displayItem("call", 1, "tool_call", content), content_refs },
      ],
      turns: [],
    },
    "thread",
  );
  return savedToolGroups(page.entries).get(page.entries[0].parts[0])![0];
}

function renderHydratedTool(tool: ToolView, GET: ReturnType<typeof vi.fn>) {
  const queries = new QueryClient();
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <ToolCall tool={tool} />
      </TransportContext>
    </QueryClientProvider>,
  );
  expect(GET).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button"));
  return queries;
}

it("groups saved exploration across request/response entries without hiding an orphan or crossing prose", () => {
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_result",
          tool_name: "other",
          tool_call_id: "edge",
          value: "orphan",
        },
        {
          kind: "tool_call",
          tool_name: "view",
          tool_call_id: "read",
          value: { file_path: "/tmp/one" },
        },
      ],
    },
    {
      position: 1,
      parts: [
        {
          kind: "tool_result",
          tool_call_id: "read",
          value: { content: "one" },
        },
        {
          kind: "tool_call",
          tool_name: "grep",
          tool_call_id: "find",
          value: { pattern: "needle" },
        },
      ],
    },
    {
      position: 2,
      parts: [
        { kind: "tool_result", tool_call_id: "find", value: { count: 1 } },
        { kind: "assistant", text: "Boundary" },
        {
          kind: "tool_call",
          tool_name: "ls",
          tool_call_id: "list",
          value: { path: "/tmp" },
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const groups = savedToolGroups(entries);
  expect(groups.get(entries[0].parts[1])?.map((tool) => tool.name)).toEqual([
    "view",
    "grep",
  ]);
  expect(groups.get(entries[1].parts[1])).toBeNull();
  render(
    <>
      {entries.map((entry) => (
        <SavedEntry key={entry.position} entry={entry} toolGroups={groups} />
      ))}
    </>,
  );
  expect(screen.getAllByRole("button", { name: /Explored/ })).toHaveLength(2);
  expect(screen.queryByText("Read content")).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: /Explored 1 file - 1 lookup/ }),
  );
  expect(screen.getByText("Read content")).toBeTruthy();
  expect(document.querySelectorAll("[data-operation-id]")).toHaveLength(2);
  expect(screen.getByText("Boundary", { selector: "p" })).toBeTruthy();
});

it("keeps attention states in collapsed groups without claiming an unrecorded result completed", () => {
  for (const tool of [
    { id: "unknown", name: "edit", stopped: true },
    { ...completed("view"), outcome: "denied" as const },
    { ...completed("web_search"), outcome: "interrupted" as const },
    { ...completed("grep"), retry: true },
  ])
    expect(activitySummary([tool]).issue).toBe(true);
  const pending = { id: "pending", name: "shell_exec", inputComplete: true };
  expect(activitySummary([{ ...pending, live: true }])).toMatchObject({
    status: "",
    running: true,
    issue: false,
  });
  expect(
    describeTool({
      ...completed("run_thread"),
      resultOmitted: true,
      result: undefined,
    }).phase,
  ).not.toBe("Run accepted");
});

it("surfaces the OpenAI adapter's failed native-search status in live and saved groups", () => {
  // NativeToolReturnPart keeps outcome=success even when OpenAI reports status=failed.
  const tool: ToolView = {
    id: "native-failed",
    name: "web_search",
    provider: "openai",
    input: { type: "search", query: "docs" },
    result: { status: "failed" },
    outcome: "success",
    inputComplete: true,
    stopped: true,
  };
  expect(describeTool(tool).phase).toBe("Failed");
  expect(activitySummary([tool])).toMatchObject({
    issue: true,
    status: "",
  });
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_name: tool.name,
          tool_call_id: tool.id,
          provider: tool.provider,
          value: tool.input,
        },
        {
          kind: "tool_result",
          tool_name: tool.name,
          tool_call_id: tool.id,
          provider: tool.provider,
          value: tool.result,
          outcome: tool.outcome,
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const saved = savedToolGroups(entries).get(entries[0].parts[0])!;
  const view = render(<ToolActivity tools={[tool]} />);
  const toggle = screen.getByRole("button", {
    name: /Browsed the web/,
  });
  expect(toggle.textContent).not.toContain("Failed");
  fireEvent.click(toggle);
  expect(screen.getByRole("status").textContent).toBe("Failed");
  view.rerender(<ToolActivity tools={saved} />);
  expect(screen.getByRole("status").textContent).toBe("Failed");
  expect(describeTool({ ...tool, provider: undefined }).failed).toBe(false);
});

it("navigates to a created Thread inline even when run admission failed, without toggling details", () => {
  render(
    <MemoryRouter>
      <Routes>
        <Route
          path="/"
          element={
            <ToolCall
              tool={{
                id: "create",
                name: "create_thread",
                input: { title: "Worker", prompt: "Investigate" },
                result: {
                  ok: false,
                  thread_id: "thread-new",
                  error: { message: "Model unavailable" },
                },
              }}
            />
          }
        />
        <Route path="/threads/:threadId" element={<p>Worker chat</p>} />
      </Routes>
    </MemoryRouter>,
  );
  const link = screen.getByRole("link", { name: "Worker" });
  expect(link.closest("button")).toBeNull();
  expect(screen.queryByText("Model unavailable")).toBeNull();
  fireEvent.click(link);
  expect(screen.getByText("Worker chat")).toBeTruthy();
});

it("links run_thread to its exact argument target and distinguishes admission from completion", () => {
  render(
    <MemoryRouter>
      <ToolCall
        tool={{
          id: "target",
          name: "run_thread",
          input: { thread_id: "thread / target", message: "Question" },
          result: {
            ok: true,
            accepted: true,
            mode: "steer",
            receipt: { receipt_id: "receipt-one" },
          },
        }}
      />
    </MemoryRouter>,
  );
  expect(
    screen.getByRole("link", { name: "Open chat" }).getAttribute("href"),
  ).toBe("/threads/thread%20%2F%20target");
  expect(screen.queryByText(/completed/i)).toBeNull();
  expect(
    describeTool({
      id: "reject",
      name: "steer_thread",
      result: { ok: false, accepted: false },
    }).phase,
  ).toBe("Not accepted");
});

it("retains saved applied diffs and explicit omission without reconstructing requested input", () => {
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_name: "edit",
          tool_call_id: "edit",
          value: {
            file_path: "/work/a",
            old_string: "requested",
            new_string: "replacement",
          },
        },
        {
          kind: "tool_result",
          tool_name: "edit",
          tool_call_id: "edit",
          value: { ok: true },
          applied_edit: {
            file_path: "/work/a",
            before: "observed before\n",
            after: "observed after\n",
            omitted: false,
          },
        },
        {
          kind: "tool_call",
          tool_name: "edit",
          tool_call_id: "big",
          value: {
            file_path: "/work/b",
            old_string: "requested",
            new_string: "replacement",
          },
        },
        {
          kind: "tool_result",
          tool_name: "edit",
          tool_call_id: "big",
          value: { ok: true },
          applied_edit: {
            file_path: "/work/b",
            before: null,
            after: null,
            omitted: true,
          },
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  render(<SavedEntry entry={entries[0]} />);
  fireEvent.click(
    screen.getByRole("button", { name: "File changes - 2 files" }),
  );
  expect(screen.getByText("-observed before")).toBeTruthy();
  expect(screen.getByText("+observed after")).toBeTruthy();
  expect(screen.getByText(/This older edit has no saved diff/)).toBeTruthy();
  expect(screen.queryByText("Requested replacement")).toBeNull();
});

it("does not pair provider search results with local calls sharing an ID", () => {
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_name: "web_search",
          tool_call_id: "same",
          provider: "openai",
          value: { query: "provider query" },
        },
        {
          kind: "tool_call",
          tool_name: "web_search",
          tool_call_id: "same",
          value: { query: "local query" },
        },
        {
          kind: "tool_result",
          tool_name: "web_search",
          tool_call_id: "same",
          provider: "openai",
          value: { status: "completed" },
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const tools = savedToolGroups(entries).get(entries[0].parts[0])!;
  expect(tools[0].result).toEqual({ status: "completed" });
  expect(tools[1].result).toBeUndefined();
  expect(activitySummary(tools).issue).toBe(true);
});

it("keeps execution failures and cancellation requests visible without interpreting native result status as execution state", () => {
  const waiting = completed("tool_execution_wait", {
    execution_id: "exec-one",
  });
  const failed = {
    ...waiting,
    resultOmitted: true,
    result: {
      execution_id: "exec-one",
      tool_name: "shell_exec",
      run_id: "run-one",
      status: "failed",
    },
  };
  expect(activitySummary([failed])).toMatchObject({
    issue: true,
    status: "Failed at last check",
  });
  expect(
    describeTool({
      ...waiting,
      result: { status: "running", data: "native result" },
    }).phase,
  ).toBe("Result received");
  expect(
    describeTool({ ...waiting, resultOmitted: true, result: undefined }).phase,
  ).toBe("Result received");
  const cancelled = {
    ...failed,
    name: "tool_execution_cancel",
    result: { ...failed.result, status: "running" },
  };
  expect(describeTool(cancelled).phase).toBe("Cancellation requested");
  expect(activitySummary([cancelled]).status).toContain(
    "1 cancellation request",
  );
  expect(
    activitySummary([{ ...waiting, result: { status: "unavailable" } }]),
  ).toMatchObject({ issue: true, status: "Unavailable" });
});

it.each([
  { value: [], externalized: true, phase: "Result received" },
  {
    value: { executions_listed: 27 },
    externalized: true,
    phase: "27 executions listed",
  },
  {
    value: [{ execution_id: "exec-one" }],
    externalized: false,
    phase: "1 execution listed",
  },
  { value: [], externalized: false, phase: "0 executions listed" },
])(
  "reports $phase for a saved execution list",
  ({ value, phase, externalized }) => {
    const tool = savedTool(
      { toolCallName: "tool_execution_info", value },
      externalized ? { value: storedRef } : undefined,
    );
    expect(describeTool(tool).phase).toBe(phase);
    render(<ToolActivity tools={[tool]} />);
    if (phase === "Result received")
      expect(screen.getByRole("button").textContent).not.toMatch(
        /executions? listed/,
      );
    else expect(screen.getByRole("button").textContent).toContain(phase);
  },
);

it("previews the same first command line for native and ACP calls without flattening scripts", () => {
  const command = "python3 - <<'PY'\nprint('body')\nPY";
  const native = completed("shell_exec", { command });
  const peer = {
    ...completed("run_command", { CommandLine: command }),
    acp: { kind: "execute", title: command },
  };
  const view = render(<ToolActivity tools={[native]} />);
  for (const tool of [native, peer]) {
    view.rerender(<ToolActivity tools={[tool]} />);
    const toggle = screen.getByRole("button", {
      name: "Run python3 - <<'PY' …",
    });
    fireEvent.click(toggle);
    expect(
      screen.getByRole("region", { name: "Command" }).textContent,
    ).toContain("print('body')");
    fireEvent.click(toggle);
  }
});

it.each([
  [" pytest -q\r\n", "pytest -q", "pytest -q"],
  ["python3 -\nprint(1)", "python3 - …", "python3 - …"],
  ["python3 -\rprint(1)", "python3 -\rprint(1)", "python3 - …"],
])("does not repeat an ACP execute title for %s", (command, title, preview) => {
  const tool = {
    ...completed("bash", { command }),
    acp: { kind: "execute", title },
  };
  expect(describeTool(tool)).toMatchObject({
    label: "Run",
    generatedLabel: true,
    summary: preview,
    command,
  });
  render(<ToolActivity tools={[tool]} />);
  expect(screen.getByRole("button", { name: `Run ${preview}` })).toBeTruthy();
});

it("keeps step categories independent of grouping and skipped outcomes", () => {
  const cases: [ToolView, string][] = [
    [completed("spawn_subagent"), "subagents"],
    [{ ...completed("invoke_subagent"), acp: {} }, "subagents"],
    [completed("note_write"), "work"],
    [{ ...completed("tool_execution_wait"), shellCommand: "pytest" }, "shell"],
    [completed("tool_execution_wait"), "executions"],
    [completed("view"), "file"],
  ];
  for (const [tool, category] of cases) {
    for (const item of [tool, { ...tool, outcome: "skipped" as const }])
      expect(stepKind(item, describeTool(item))).toBe(category);
  }
});

it("does not label a queued receipt as a finished command", () => {
  const tool = {
    ...completed("shell_exec", { command: "pytest -q" }),
    result: {
      type: "tool_execution_receipt",
      execution_id: "exec-one",
      tool_name: "shell_exec",
      status: "queued",
    },
  };
  expect(activitySummary([tool])).toMatchObject({
    title: "Shell - 1 operation",
    status: "Moved to background",
  });
  expect(
    activitySummary([{ ...tool, result: { status: { phase: "running" } } }]),
  ).toMatchObject({
    title: "Shell - 1 operation",
    status: "Running at last check",
  });
});

it("renders saved Shell retrieval failures and output with exact receipt provenance", () => {
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_name: "shell_exec",
          tool_call_id: "start",
          value: { command: "pytest -q" },
        },
        {
          kind: "tool_result",
          tool_name: "shell_exec",
          tool_call_id: "start",
          value: {
            type: "tool_execution_receipt",
            tool_name: "shell_exec",
            execution_id: "exec-one",
            status: "running",
          },
        },
        {
          kind: "tool_call",
          tool_name: "shell_wait",
          tool_call_id: "wait",
          value: { process_id: "exec-one" },
        },
        {
          kind: "tool_result",
          tool_name: "shell_wait",
          tool_call_id: "wait",
          value: { process_id: "exec-one", status: { phase: "running" } },
        },
        {
          kind: "tool_call",
          tool_name: "tool_execution_result",
          tool_call_id: "result",
          value: { execution_id: "exec-one" },
        },
        {
          kind: "tool_result",
          tool_name: "tool_execution_result",
          tool_call_id: "result",
          value: {
            ok: true,
            status: { phase: "exited", exit_code: 7 },
            stderr: { text: "test failed", coverage: "partial" },
          },
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const groups = savedToolGroups(entries);
  expect(describeTool(groups.get(entries[0].parts[0])![1]).summary).toBe(
    "pytest -q",
  );
  const result = groups.get(entries[0].parts[4])![0];
  expect(describeTool(result)).toMatchObject({
    failed: true,
    command: "pytest -q",
    label: "Retrieve tool result",
  });
  render(<ToolActivity tools={[result]} />);
  fireEvent.click(
    screen.getByRole("button", {
      name: "Retrieve tool result pytest -q Failed",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Input & result" }));
  expect(screen.getByRole("region", { name: "Input" }).textContent).toContain(
    "exec-one",
  );
  expect(screen.getByText("test failed")).toBeTruthy();
  expect(screen.getByText(/Exit 7/)).toBeTruthy();
  expect(screen.getByText(/Partial process output/)).toBeTruthy();
  // A page-edge result with no visible receipt must remain generic.
  const orphan = savedToolGroups([
    { ...entries[0], parts: entries[0].parts.slice(4) },
  ]).get(entries[0].parts[4])![0];
  expect(describeTool(orphan)).toMatchObject({ shell: false, failed: false });
});

it("uses later Shell observations instead of stale launch state (receipt: false)", () => {
  const reference = "process-one";
  const start: ToolView = {
    ...completed("shell_exec", { command: "pytest -q" }),
    result: { process_id: reference, status: { phase: "running" } },
  };
  const wait: ToolView = {
    ...completed("shell_wait", { process_id: reference }),
    // Retained native results need not repeat the control reference.
    result: { ok: true, status: { phase: "exited", exit_code: 0 } },
  };
  expect(activitySummary([start, wait])).toMatchObject({
    title: "Ran 1 command",
    status: "",
    issue: false,
  });
  expect(
    activitySummary([
      start,
      { ...wait, result: { status: { phase: "running" } } },
    ]).status,
  ).toBe("Running at last check");
  // Another handle or child cannot settle the launch observation.
  expect(
    activitySummary([start, { ...wait, input: { process_id: "other" } }])
      .status,
  ).toBe("Running at last check");
  expect(
    activitySummary([start, { ...wait, subagentRunId: "child" }]).status,
  ).toBe("Running at last check");
  expect(
    activitySummary([start, { ...wait, result: { ok: true } }]).status,
  ).toBe("Running at last check");
  const failed = {
    ...wait,
    result: { status: { phase: "exited", exit_code: 7 } },
  };
  expect(activitySummary([start, failed])).toMatchObject({
    issue: true,
    status: "",
  });
  expect(describeTool(start).phase).toBe("Running at last check");
});

it("requests grouped work only on expansion and waits for all omitted result fields", async () => {
  const refFor = (field: string): DisplayContentTarget => ({
    threadId: "thread",
    continuation: "C0",
    item: "call",
    ordinal: 1,
    field,
    ref: {
      id: `inline-${field}`,
      media_type: "application/json",
      size_bytes: 800,
      preview: "",
    },
  });
  const fields = [refFor("value"), refFor("result_parts")];
  const pending = new Map<string, (value: unknown) => void>();
  const GET = vi.fn(
    async (_path, { params }) =>
      new Promise((resolve) => {
        pending.set(params.path.field, resolve);
      }),
  );
  const queries = new QueryClient();
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <ToolActivity
          tools={[
            {
              ...completed("shell_exec", { command: "printf smoke-test" }),
              contentTargets: fields,
              resultOmitted: true,
            },
          ]}
        />
      </TransportContext>
    </QueryClientProvider>,
  );
  expect(GET).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /printf smoke-test/ }));
  fireEvent.click(screen.getByRole("button", { name: "Input & result" }));
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
  await act(async () =>
    pending.get("value")!({ data: { value: { ok: true } } }),
  );
  expect(screen.getByText("Result omitted by the server.")).toBeTruthy();
  await act(async () =>
    pending.get("result_parts")!({
      data: { value: [{ type: "text", text: "Full result" }] },
    }),
  );
  await waitFor(() =>
    expect(screen.queryByText("Result omitted by the server.")).toBeNull(),
  );
  queries.clear();
});

const retryPreview = "Invalid argument. " + "x".repeat(494);
const retryFull = `${retryPreview} Full validation reason: expected a list.`;

it.each([
  { field: "value", independentText: false },
  { field: "result", independentText: false },
  { field: "value", independentText: true },
])(
  "hydrates retry $field without replacing independent failure text ($independentText)",
  async ({ field, independentText }) => {
    let finish!: (response: { data: { value: string } }) => void;
    const GET = vi.fn(() => new Promise((resolve) => (finish = resolve)));
    const tool = savedTool(
      {
        toolCallName: "verify_input",
        toolCallId: "validate-one",
        retry: true,
        [field]: retryPreview,
        // Even identical previews can come from an independent text field.
        ...(independentText ? { text: retryPreview } : {}),
      },
      {
        [field]: {
          ...storedRef,
          size_bytes: retryFull.length,
          preview: retryPreview,
        },
      },
    );
    const queries = renderHydratedTool(tool, GET);
    await screen.findByText("Loading…");
    expect(GET).toHaveBeenCalledTimes(1);
    await act(async () => finish({ data: { value: retryFull } }));
    await waitFor(() => expect(screen.queryByText("Loading…")).toBeNull());
    expect(
      await screen.findByText(independentText ? retryPreview : retryFull, {
        selector: '[role="status"]',
      }),
    ).toBeTruthy();
    if (independentText) expect(screen.queryByText(retryFull)).toBeNull();
    queries.clear();
  },
);

const exactEdit = {
  file_path: "/work/file",
  before: "observed before\n",
  after: "observed after\n",
};

it.each([
  { data: { value: exactEdit }, hasDiff: true },
  { data: { value: { file_path: exactEdit.file_path } }, hasDiff: false },
  { data: { value: exactEdit, truncated: true }, hasDiff: false },
])(
  "only reports a missing saved diff after a successful but unusable response ($data)",
  async ({ data, hasDiff }) => {
    let fail!: (reason: Error) => void;
    const GET = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise((_resolve, reject) => {
            fail = reject;
          }),
      )
      .mockResolvedValue({ data });
    const tool = savedTool(
      {
        toolCallName: "edit",
        arguments: {
          file_path: exactEdit.file_path,
          old_string: "requested",
          new_string: "replacement",
        },
        value: { ok: true },
        applied_edit: { file_path: exactEdit.file_path, omitted: true },
      },
      { applied_edit: storedRef },
    );
    const queries = renderHydratedTool(tool, GET);
    await waitFor(() => expect(GET).toHaveBeenCalledTimes(1));
    expect(screen.getByText("Loading…")).toBeTruthy();
    expect(screen.queryByText(/This older edit has no saved diff/)).toBeNull();
    expect(screen.queryByText("Requested replacement")).toBeNull();
    await act(async () => fail(new Error("Read failed")));
    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByText(/This older edit has no saved diff/)).toBeNull();
    expect(screen.queryByText("Requested replacement")).toBeNull();
    fireEvent.click(retry);
    if (hasDiff) {
      expect(await screen.findByText("+observed after")).toBeTruthy();
      expect(
        screen.queryByText(/This older edit has no saved diff/),
      ).toBeNull();
    } else {
      expect(
        await screen.findByText(/This older edit has no saved diff/),
      ).toBeTruthy();
      expect(screen.queryByText("+observed after")).toBeNull();
    }
    queries.clear();
  },
);
