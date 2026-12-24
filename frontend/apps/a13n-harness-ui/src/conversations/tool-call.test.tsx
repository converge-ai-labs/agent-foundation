// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  fireEvent,
  within,
} from "@testing-library/react";
import { ToolCall, OpenHostFile, editPatch } from "./tool-call";
import { describeTool, savedTools, savedToolGroups } from "./tool-presentation";
import { LiveOutput, SavedEntry } from "./transcript";
import type { Schema } from "../transport/client";
import { MemoryRouter } from "react-router";
import {
  GuestAccessContext,
  GuestThreadIdsContext,
} from "../transport/context";
import { DebugProvider } from "../shell/debug";
import { i18n } from "../i18n";
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
});

it("pairs loaded calls with results once, retaining page-edge results and repeated call IDs", () => {
  const entries = [
    {
      position: 0,
      parts: [
        { kind: "tool_result", tool_call_id: "orphan", value: "edge" },
        {
          kind: "tool_call",
          tool_call_id: "same",
          tool_name: "edit",
          value: { file_path: "/tmp/a", old_string: "old", new_string: "new" },
        },
      ],
    },
    {
      position: 1,
      parts: [
        {
          kind: "tool_result",
          tool_call_id: "same",
          outcome: "denied",
          value: "No permission",
        },
        { kind: "tool_call", tool_call_id: "same", tool_name: "view" },
        {
          kind: "tool_call",
          tool_call_id: "hidden",
          metadata: { display: false },
        },
      ],
    },
    {
      position: 2,
      parts: [
        { kind: "tool_result", tool_call_id: "same", value: { content: "ok" } },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const tools = savedTools(entries);
  expect(tools.get(entries[0].parts[0])?.result).toBe("edge");
  expect(tools.get(entries[0].parts[1])?.outcome).toBe("denied");
  expect(tools.get(entries[1].parts[0])).toBeNull();
  expect(tools.get(entries[1].parts[1])?.result).toEqual({ content: "ok" });
  expect(tools.has(entries[1].parts[2])).toBe(false);
  render(
    <>
      {entries.map((entry) => (
        <SavedEntry
          key={entry.position}
          entry={entry}
          toolGroups={savedToolGroups(entries)}
        />
      ))}
    </>,
  );
  expect(screen.getAllByText("Denied")).toHaveLength(1);
  expect(document.querySelectorAll("[data-tool-id]")).toHaveLength(3);
});

it("keeps input completion distinct from execution success and handles failure envelopes", () => {
  const tool = { id: "a", name: "shell_exec", input: '{"command":' };
  expect(describeTool(tool).phase).toBe("Receiving input");
  expect(describeTool({ ...tool, inputComplete: true }).phase).toBe(
    "Awaiting result",
  );
  expect(
    describeTool({ ...tool, inputComplete: true, stopped: true }).phase,
  ).toBe("No result recorded");
  expect(
    describeTool({ ...tool, result: { ok: true, status: { exit_code: 2 } } })
      .phase,
  ).toBe("Failed");
  expect(
    describeTool({
      ...tool,
      result: { ok: false, error: { message: "Not found" } },
    }).errorText,
  ).toBe("Not found");
  expect(
    describeTool({ id: "a", name: "write", input: { mode: "a" } }).label,
  ).toBe("Append");
});

it("retains every replacement line and missing-newline markers beyond the diff budget", () => {
  const before = Array.from({ length: 2001 }, (_, i) => `before ${i}`);
  const after = Array.from({ length: 2001 }, (_, i) => `after ${i}`);
  const patch = editPatch({
    file_path: "/tmp/large",
    before: before.join("\n"),
    after: after.join("\n"),
  });
  const marker = ["\\ No newline at end of file"];
  expect(patch.hunks).toEqual([
    {
      oldStart: 1,
      oldLines: 2001,
      newStart: 1,
      newLines: 2001,
      lines: [
        ...before.map((line) => `-${line}`),
        ...marker,
        ...after.map((line) => `+${line}`),
        ...marker,
      ],
    },
  ]);
});

it("shows actual applied content without confusing source +++ lines or missing final newlines", () => {
  const edit = { file_path: "/tmp/a", before: "++old", after: "++new" };
  const lines = editPatch(edit)?.hunks[0].lines;
  expect(lines).toContain("-++old");
  expect(lines).toContain("+++new");
  expect(lines).toContain("\\ No newline at end of file");
  expect(
    editPatch({ ...edit, before: "x".repeat(512 * 1024 + 1) }).hunks[0].lines,
  ).toContain(`-${"x".repeat(512 * 1024 + 1)}`);
  render(
    <ToolCall
      tool={{
        id: "a",
        name: "edit",
        edit,
        result: "late failure",
        outcome: "failed",
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
  expect(screen.getByText("Applied edit")).toBeTruthy();
  expect(screen.getByText("+1")).toBeTruthy();
  expect(screen.queryByText("Requested replacement")).toBeNull();
});

it("keeps shell output readable and exposes complete input and result without Debug", () => {
  const { container } = render(
    <LiveOutput
      gap={false}
      blocks={[
        { id: "one", kind: "assistant", text: "Before" },
        {
          id: "two",
          kind: "tool",
          name: "shell_exec",
          text: '{"command":"printf hello"}',
          result: JSON.stringify({
            status: { phase: "exited", exit_code: 0 },
            stdout: { text: "hello", content_complete: false },
            stderr: { text: "warning" },
          }),
          done: true,
        },
        { id: "three", kind: "assistant", text: "After" },
      ]}
    />,
    { wrapper: DebugProvider },
  );
  const html = container.innerHTML;
  expect(html.indexOf("Before")).toBeLessThan(
    html.indexOf('data-tool-id="two"'),
  );
  expect(html.indexOf('data-tool-id="two"')).toBeLessThan(
    html.indexOf("After"),
  );
  fireEvent.click(screen.getByRole("button", { name: "Run printf hello" }));
  expect(
    within(screen.getByRole("region", { name: "stdout" })).getByText("hello"),
  ).toBeTruthy();
  expect(screen.getByText("warning")).toBeTruthy();
  expect(screen.getByText(/Partial process output/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Input & result" }));
  expect(screen.getByRole("button", { name: "Raw" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Raw" }));
  expect(screen.getByRole("region", { name: "Input" }).textContent).toContain(
    '{"command":"printf hello"}',
  );
  expect(screen.getByRole("region", { name: "Result" }).textContent).toContain(
    '"content_complete":false',
  );
  expect(screen.getByText("warning")).toBeTruthy();
});

it("expands CodeAct with Python highlighting, nested outcomes, and uncertain effects", async () => {
  render(
    <ToolCall
      tool={{
        id: "code",
        name: "run_code",
        acp: { name: "mcp__harness-host__run_code", kind: "execute" },
        input: { code: "await browser_act()" },
        codeact: {
          execution_id: "exec",
          kind: "inline",
          status: "timed_out",
          error_type: "TimeoutError",
          side_effect_uncertain: true,
          call_count: 3,
          omitted_calls: 1,
          calls: [
            {
              ordinal: 1,
              tool: "browser_observe",
              outcome: "completed",
              duration_ms: 42,
            },
            {
              ordinal: 2,
              tool: "browser_act",
              outcome: "failed",
              error_type: "BrowserError",
            },
          ],
        },
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Run code" }));
  const rows = within(
    screen.getByRole("list", { name: "Tool calls" }),
  ).getAllByRole("listitem");
  expect(within(rows[0]).getByText("browser_observe")).toBeTruthy();
  expect(within(rows[0]).getByText("Completed")).toBeTruthy();
  expect(within(rows[1]).getByText("browser_act")).toBeTruthy();
  expect(within(rows[1]).getByText("Failed")).toBeTruthy();
  expect(within(rows[1]).getByText("BrowserError")).toBeTruthy();
  expect(screen.queryByText("42 ms")).toBeNull();
  expect(screen.getByText("1 call omitted")).toBeTruthy();
  expect(screen.getByText("Some actions may have taken effect.")).toBeTruthy();
  expect(screen.getByText(/TimeoutError/)).toBeTruthy();
  expect((await screen.findByText("await")).closest("code")?.textContent).toBe(
    "await browser_act()",
  );
});

it("keeps the program path as the summary during a nested browser call", () => {
  const tool = {
    id: "program",
    live: true,
    name: "run_program",
    input: { path: "demo.codeact.py" },
    codeact: {
      execution_id: "exec",
      kind: "program" as const,
      status: "running" as const,
      call_count: 1,
      calls: [{ ordinal: 1, tool: "browser_act", outcome: "running" as const }],
    },
  };
  expect(describeTool(tool)).toMatchObject({
    label: "Run program",
    summary: "demo.codeact.py",
  });
  render(<ToolCall tool={tool} />);
  fireEvent.click(
    screen.getByRole("button", { name: /Run program demo.codeact.py/ }),
  );
  expect(screen.getByText("browser_act")).toBeTruthy();
});

it("discloses omitted input and results instead of presenting empty data as complete", () => {
  render(
    <ToolCall
      tool={{
        id: "omitted",
        name: "lookup",
        inputOmitted: true,
        resultOmitted: true,
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /lookup/ }));
  fireEvent.click(screen.getByRole("button", { name: "Input & result" }));
  expect(screen.getByText("Input omitted by the server.")).toBeTruthy();
  expect(screen.getByText("Result omitted by the server.")).toBeTruthy();
});

it.each([
  ["interrupted", "Interrupted", "Run interrupted"],
  [
    "skipped",
    "Skipped",
    "Tool not executed because a final result was reached.",
  ],
] as const)(
  "presents %s without claiming an execution result",
  (outcome, phase, result) => {
    const tool = { id: outcome, name: "edit", result, outcome };
    expect(describeTool(tool).phase).toBe(phase);
    render(<ToolCall tool={tool} />);
    expect(screen.getByText(phase, { exact: true })).toBeTruthy();
    expect(screen.queryByText("Result received")).toBeNull();
  },
);

it("renders multi-edit requested fragments as diffs without claiming applied evidence", () => {
  render(
    <ToolCall
      tool={{
        id: "multi",
        name: "multi_edit",
        input: {
          file_path: "/tmp/test.py",
          edits: [
            { old_string: "before-one", new_string: "after-one" },
            { old_string: "before-two", new_string: "after-two" },
          ],
        },
        result: { ok: true },
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /Edit/ }));
  expect(screen.getAllByText("Requested replacement")).toHaveLength(2);
  expect(screen.queryByText("Applied edit")).toBeNull();
  expect(screen.getByText("+after-one")).toBeTruthy();
  expect(screen.getByText("-before-two")).toBeTruthy();
});

const questionTool = {
  id: "question",
  name: "ask_user_question",
  input: {
    questions: [
      {
        header: "Scope",
        question: "Which scope?",
        options: [
          { label: "WebUI", description: "Only the browser surface" },
          { label: "All", description: "Every surface" },
        ],
      },
      {
        header: "Checks",
        question: "Which checks?",
        multiSelect: true,
        options: [
          { label: "Tests", description: "Run tests" },
          { label: "Browser", description: "Check rendering" },
        ],
      },
    ],
  },
  result: {
    answers: { "Which scope?": "WebUI", "Which checks?": ["Tests", "Browser"] },
  },
};

it("preserves free-text and general responses in live and saved question receipts", () => {
  const result = {
    answers: { "Which scope?": "A custom scope\nwith a second line" },
    response: "Please keep the rest unchanged.",
  };
  const { unmount } = render(
    <LiveOutput
      gap={false}
      blocks={[
        {
          id: "question",
          kind: "tool",
          name: questionTool.name,
          text: JSON.stringify(questionTool.input),
          result: JSON.stringify(result),
          done: true,
        },
      ]}
    />,
  );
  expect(screen.getByText(/A custom scope/).textContent).toBe(
    result.answers["Which scope?"],
  );
  expect(screen.getByText("Please keep the rest unchanged.")).toBeTruthy();
  expect(screen.getByText("Which scope?")).toBeTruthy();
  expect(screen.queryByText("Only the browser surface")).toBeNull();
  unmount();
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_call_id: "q",
          tool_name: questionTool.name,
          value: questionTool.input,
        },
      ],
    },
    {
      position: 1,
      parts: [
        {
          kind: "tool_result",
          tool_call_id: "q",
          value: result,
          outcome: "success",
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  render(
    <>
      {entries.map((entry) => (
        <SavedEntry
          key={entry.position}
          entry={entry}
          toolGroups={savedToolGroups(entries)}
        />
      ))}
    </>,
  );
  expect(screen.getAllByRole("region", { name: "Answers" })).toHaveLength(1);
  expect(screen.getByText("Scope")).toBeTruthy();
  expect(screen.getByText("Which scope?")).toBeTruthy();
  expect(screen.queryByText("Only the browser surface")).toBeNull();
  expect(screen.getByText(/A custom scope/).textContent).toBe(
    result.answers["Which scope?"],
  );
});

it("keeps missing, omitted, malformed and unsuccessful question results visible without claiming an answer", () => {
  for (const changes of [
    { result: undefined },
    { result: { answers: {} } },
    { result: { answers: { "Which scope?": [42] } } },
    { resultOmitted: true },
    { outcome: "failed" as const },
    { outcome: "denied" as const },
    { outcome: "interrupted" as const },
    { outcome: "retried" as const },
    { retry: true },
  ]) {
    const { unmount } = render(
      <ToolCall tool={{ ...questionTool, ...changes }} />,
    );
    expect(screen.queryByRole("region", { name: "Answers" })).toBeNull();
    expect(screen.getByRole("region", { name: "Question" })).toBeTruthy();
    unmount();
  }
});

it("pairs screenshot attachments with saved results and renders the same image affordance live", () => {
  const images = [
    {
      thread_id: "thread-one",
      attachment: {
        attachment_id: "attachment-screen",
        name: "desktop.png",
        media_type: "image/png",
        size: 128,
      },
    },
  ];
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_name: "computer_observe",
          tool_call_id: "capture",
        },
      ],
    },
    {
      position: 1,
      parts: [
        {
          kind: "tool_result",
          tool_name: "computer_observe",
          tool_call_id: "capture",
          value: { ok: true },
          tool_images: images,
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const tools = savedTools(entries);
  expect(tools.get(entries[0].parts[0])?.images).toEqual(images);
  expect(tools.get(entries[1].parts[0])).toBeNull();
});

it.each([
  ["ls", '{"path":"/actual",', { path: "/actual" }, "/actual"],
  ["list_models", '{"query":', { query: "model-one" }, "model-one"],
])(
  "does not infer %s default targets from unfinished arguments",
  (name, input, complete, target) => {
    const pending = { id: "pending", name, input };
    expect(describeTool(pending)).toMatchObject({
      summary: "",
      phase: "Receiving input",
    });
    expect(
      describeTool({ ...pending, input: complete, inputComplete: true }),
    ).toMatchObject({ summary: target, phase: "Awaiting result" });
  },
);

it("renders retained execution receipts as handoffs in live and saved tools", () => {
  const receipt = {
    type: "tool_execution_receipt",
    execution_id: "exec-lookup",
    tool_name: "lookup",
    status: "running",
  };
  const tool = { id: "call", name: "lookup", result: receipt };
  expect(describeTool(tool).phase).toBe("Moved to background");
  expect(describeTool({ ...tool, result: JSON.stringify(receipt) }).phase).toBe(
    "Moved to background",
  );
  expect(
    describeTool({ ...tool, result: { ...receipt, type: undefined } }).phase,
  ).toBe("Result received");
  const entries = [
    {
      position: 0,
      parts: [
        {
          kind: "tool_call",
          tool_call_id: "call",
          tool_name: "lookup",
          value: {},
        },
        { kind: "tool_result", tool_call_id: "call", value: receipt },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  const saved = savedTools(entries).get(entries[0].parts[0])!;
  expect(describeTool(saved).phase).toBe("Moved to background");
  render(<ToolCall tool={saved} />);
  expect(screen.getByText("Moved to background")).toBeTruthy();
  expect(screen.queryByText("Result received")).toBeNull();
});

it("only links known guest chats in tool actions and lists, without host file actions", () => {
  const openFile = vi.fn();
  const access = {
    grant: { scope: "thread", target_id: "thread-coordinator" },
  } as Schema<"ShareAccess">;
  render(
    <MemoryRouter basename="/share/test" initialEntries={["/share/test/"]}>
      <GuestAccessContext value={access}>
        <GuestThreadIdsContext
          value={new Set(["thread-coordinator", "thread-worker"])}
        >
          <OpenHostFile value={openFile}>
            <ToolCall
              tool={{
                id: "worker",
                name: "create_worker",
                input: { title: "In scope" },
                result: { thread_id: "thread-worker" },
              }}
            />
            <ToolCall
              tool={{
                id: "send",
                name: "send_thread_message",
                input: { thread_id: "live", message: "External message" },
                result: { ok: true },
              }}
            />
            <ToolCall
              tool={{
                id: "list",
                name: "list_threads",
                result: {
                  threads: [
                    {
                      thread_id: "thread-coordinator",
                      title: "Coordinator home",
                    },
                    { thread_id: "thread_bot", title: "Outside" },
                  ],
                },
              }}
            />
            <ToolCall
              tool={{
                id: "file",
                name: "view",
                input: { file_path: "/tmp/hidden" },
                result: "Recorded file",
                hostLocations: [{ alias: "workspace", path: "/tmp/hidden" }],
              }}
            />
          </OpenHostFile>
        </GuestThreadIdsContext>
      </GuestAccessContext>
    </MemoryRouter>,
  );
  for (const label of [
    /Start worker/,
    /Message chat/,
    /Find chats/,
    /Read \/tmp\/hidden/,
  ]) {
    fireEvent.click(screen.getByRole("button", { name: label }));
  }
  expect(
    screen.getByRole("link", { name: "In scope" }).getAttribute("href"),
  ).toBe("/share/test/threads/thread-worker");
  expect(
    screen.getByRole("link", { name: "Coordinator home" }).getAttribute("href"),
  ).toBe("/share/test/threads/thread-coordinator");
  expect(screen.queryByRole("link", { name: "Outside" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Open chat" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Open on host" })).toBeNull();
});

it("renders all ACP diffs, leaves reported paths inert, and shows read-only terminal output", () => {
  const open = vi.fn();
  render(
    <OpenHostFile value={open}>
      <ToolCall
        tool={{
          id: "peer-edit",
          name: "edit_file",
          result: "",
          outcome: "success",
          acp: {
            locations: [{ path: "/project/first.txt", line: 5 }],
            content: [
              {
                type: "diff",
                path: "/project/first.txt",
                oldText: null,
                newText: "new file contents",
              },
              {
                type: "diff",
                path: "/project/second.txt",
                oldText: "old line",
                newText: "changed line",
              },
            ],
            terminalPreview: {
              text: "checked both files",
              exited: true,
              exitCode: 2,
              signal: "SIGTERM",
            },
          },
        }}
      />
    </OpenHostFile>,
  );
  fireEvent.click(screen.getByRole("button", { name: /^Edit / }));
  expect(screen.getByText("+new file contents")).toBeTruthy();
  expect(screen.getByText("+changed line")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /first\.txt:5/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Open on host" })).toBeNull();
  const preview = screen.getByRole("region", { name: "Peer terminal output" });
  expect(preview.textContent).toContain("checked both files");
  expect(preview.textContent).toContain("SIGTERM");
  expect(within(preview).queryByRole("textbox")).toBeNull();
});
