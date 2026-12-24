import { displayFixture, displayItem } from "./test-display-fixture";
// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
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
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { backgroundItems } from "./background-work";
import { ChildControlsProvider } from "./child-controls";
import { BackgroundPanel } from "./background-panel";
import { BackgroundScope } from "./background-context";
import { BackgroundCard, BackgroundToggle } from "./background-card";
import { FocusDisplay } from "./stream";
import { ConversationTranscript } from "./transcript";
import { ToolActivity, ToolCall } from "./tool-call";
import { executionHeaders } from "./background-links";
import { ChildInputLabels, InputContent } from "./input-content";

const t = (key: string) => key;
const live = vi.hoisted(() => ({ display: null as unknown, revision: 0 }));
vi.mock("./live-threads", () => ({ useLiveThread: () => live }));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});
const child = (id: string, state = "succeeded", segment = 0) =>
  ({
    execution_id: `exec-${id}-${segment}`,
    child_thread_id: id,
    parent_thread_id: "root",
    root_thread_id: "root",
    child_run_id: "run",
    subagent_name: `Agent ${id}`,
    segment_index: segment,
    persisted_status: state,
    local_status: state === "running" ? "active" : "unavailable",
    resumable: state === "succeeded",
    created_at: "2026-11-12T00:00:00Z",
    updated_at: "2026-11-12T00:00:01Z",
    available_actions: state === "running" ? ["steer", "cancel"] : [],
  }) as Schema<"ChildExecutionView">;

it("deduplicates background Shell observations and leaves foreground executions out", () => {
  const tool = {
    execution_id: "exec-shell",
    tool_name: "shell_exec",
    foreground_released: true,
    status: "running",
    available_actions: ["cancel"],
  } as Schema<"ToolExecutionView">;
  expect(
    backgroundItems(
      "root",
      [],
      [tool],
      [
        {
          runId: "run",
          processId: "exec-shell",
          command: "pnpm dev",
          phase: "running",
          background: true,
        },
      ],
      t,
    ),
  ).toHaveLength(1);
  expect(
    backgroundItems(
      "root",
      [],
      [{ ...tool, foreground_released: false }],
      [],
      t,
    ),
  ).toHaveLength(0);
});
it("shows client tools but leaves asynchronous questions to the composer", () => {
  const tools = ["ask_user_question", "client_tool"].map(
    (kind) =>
      ({
        execution_id: kind,
        tool_name: kind,
        status: "running",
        foreground_released: true,
        external_kind: kind,
        available_actions: ["cancel"],
      }) as Schema<"ToolExecutionView">,
  );
  expect(
    backgroundItems("root", [], tools, [], t).map(
      (item) => item.tool?.execution_id,
    ),
  ).toEqual(["client_tool"]);
});

function setup(
  children: Schema<"ChildExecutionView">[],
  tools: Schema<"ToolExecutionView">[] = [],
  closeOnOpen = false,
  work: unknown = {
    tasks: { total: 0, available: true, page: { tasks: [] } },
    notes: { total: 0, available: true, page: { notes: [] } },
  },
) {
  live.display = new FocusDisplay();
  const GET = vi.fn(
    async (
      path: string,
      _init?: { params?: { query?: Record<string, unknown> } },
    ): Promise<{ data: unknown }> => {
      if (path.endsWith("/work")) {
        if (work instanceof Error) throw work;
        return { data: work };
      }
      if (path.endsWith("/children"))
        return { data: { executions: [...children], total: children.length } };
      if (path.endsWith("/tool-executions")) return { data: [...tools] };
      if (path.endsWith("/output"))
        return {
          data: { state: "available", text: "result", truncated: false },
        };
      if (path.endsWith("/display"))
        return {
          data: displayFixture({
            entries: tools.map((tool, position) => ({
              position,
              message_kind: "request",
              parts: [
                {
                  kind: "tool_call",
                  tool_call_id: tool.tool_call_id,
                  tool_name: tool.tool_name,
                  value: { command: "pnpm test" },
                },
                {
                  kind: "tool_result",
                  tool_call_id: tool.tool_call_id,
                  tool_name: tool.tool_name,
                  value: {
                    type: "tool_execution_receipt",
                    execution_id: tool.execution_id,
                  },
                },
              ],
            })),
            turns: [],
            total: tools.length,
          }),
        };
      if (path.endsWith("/inputs")) return { data: { turns: [] } };
      return {
        data: {
          thread: {
            thread_id: "root",
            configuration: { agent_source: { kind: "live" } },
          },
        },
      };
    },
  );
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const open = vi.fn();
  const POST = vi.fn(async (): Promise<{ data: unknown }> => ({
    data: { accepted: true, execution_id: "exec-one-0" },
  }));
  const openFiles = vi.fn();
  const view = (id: string, content?: React.ReactNode) => (
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { GET, POST } } as unknown as Transport}
      >
        <MemoryRouter>
          <ChildControlsProvider>
            <BackgroundScope
              threadId={id}
              linkActions={{ openFiles }}
              onOpen={open}
              closeOnOpen={closeOnOpen}
            >
              <BackgroundToggle />
              <BackgroundCard />
              {content}
            </BackgroundScope>
          </ChildControlsProvider>
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>
  );
  return { view, open, openFiles, GET, POST, query };
}
it("stays closed as work arrives, remembers open per Thread, and only exposes permitted controls", async () => {
  const user = userEvent.setup();
  const children = [
    child("one", "running"),
    { ...child("uncontrolled", "running"), available_actions: [] },
  ];
  const test = setup(children);
  const page = render(test.view("root"));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Activity" }).textContent,
    ).toContain("2"),
  );
  expect(screen.queryByRole("region", { name: "Activity" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Activity" }));
  expect(screen.getAllByRole("button", { name: "Stop subagent" })).toHaveLength(
    1,
  );
  await user.click(screen.getByRole("button", { name: /Agent one/ }));
  expect(test.open).toHaveBeenCalledWith(
    expect.objectContaining({ id: "one", kind: "child" }),
  );
  page.rerender(test.view("another"));
  expect(screen.queryByRole("region", { name: "Activity" })).toBeNull();
  page.rerender(test.view("root"));
  expect(screen.getByRole("region", { name: "Activity" })).toBeTruthy();
});

function setupWorktreeMenu() {
  const test = setup([]);
  test.query.setQueryData(["thread-links", "root"], {
    worktrees: [{ path: "/review/atlas", branch: "checkout", state: "ready" }],
    urls: [],
  });
  test.query.setQueryDefaults(["thread-links"], { staleTime: Infinity });
  render(test.view("root"));
  return test;
}

it("opens a linked worktree menu on click, not hover, and routes Files to its path", async () => {
  const user = userEvent.setup();
  const test = setupWorktreeMenu();
  await user.click(screen.getByRole("button", { name: "Activity" }));
  const row = await screen.findByRole("button", { name: /atlas/ });
  vi.useFakeTimers();
  try {
    fireEvent.pointerEnter(row, { pointerType: "mouse" });
    fireEvent.mouseEnter(row);
    fireEvent.mouseMove(row);
    act(() => vi.advanceTimersByTime(250));
    expect(screen.queryByRole("menu")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
  await user.click(row);
  const menu = within(await screen.findByRole("menu"));
  expect(menu.queryByRole("menuitem", { name: "Terminal" })).toBeNull();
  expect(menu.getByRole("menuitem", { name: "Unlink" })).toBeTruthy();
  await user.click(menu.getByRole("menuitem", { name: "Files" }));
  expect(test.openFiles).toHaveBeenCalledWith("/review/atlas");
});

it.each(["{Enter}", "[Space]", "{ArrowDown}"])(
  "opens a linked worktree menu with %s and supports keyboard selection",
  async (key) => {
    const user = userEvent.setup();
    const test = setupWorktreeMenu();
    await user.click(screen.getByRole("button", { name: "Activity" }));
    const row = await screen.findByRole("button", { name: /atlas/ });
    row.focus();
    await user.keyboard(key);
    const files = await screen.findByRole("menuitem", { name: "Files" });
    await waitFor(() => expect(document.activeElement).toBe(files));
    await user.keyboard("{Enter}");
    expect(test.openFiles).toHaveBeenCalledWith("/review/atlas");
  },
);

it("offers full history only when the preview omits items", async () => {
  const user = userEvent.setup();
  const test = setup([
    child("one"),
    child("two"),
    child("three"),
    child("four"),
  ]);
  render(test.view("root"));
  await user.click(screen.getByRole("button", { name: "Activity" }));
  await user.click(await screen.findByRole("button", { name: "View all" }));
  expect(test.open).toHaveBeenCalledWith(
    expect.objectContaining({ kind: "subagents", threadId: "root" }),
  );
});

it("collapses Activity groups independently without opening a resource", async () => {
  const user = userEvent.setup();
  const test = setup(
    [child("one")],
    [
      {
        execution_id: "exec-tool",
        tool_name: "report",
        foreground_released: true,
        status: "running",
        available_actions: ["cancel"],
      } as Schema<"ToolExecutionView">,
    ],
  );
  render(test.view("root"));
  await user.click(screen.getByRole("button", { name: "Activity" }));
  const agents = await screen.findByRole("button", {
    name: "Subagents 1",
    expanded: true,
  });
  expect(screen.getByRole("button", { name: /Agent one/ })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "View all" })).toBeNull();
  await user.click(agents);
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: /Agent one/ })).toBeNull(),
  );
  expect(
    screen.getByRole("button", { name: "Tool calls 1", expanded: true }),
  ).toBeTruthy();
  expect(test.open).not.toHaveBeenCalled();
  await user.keyboard("{Enter}");
  await user.click(await screen.findByRole("button", { name: /Agent one/ }));
  expect(test.open).toHaveBeenCalledWith(
    expect.objectContaining({ id: "one", kind: "child" }),
  );
});

it.each([
  {
    tasks: { available: true, page: { tasks: [] } },
    notes: { available: true, page: { notes: [] } },
  },
])(
  "shows one empty state when work sections have no displayable items (%#)",
  async (work) => {
    render(setup([], [], false, work).view("root"));
    await userEvent.click(screen.getByRole("button", { name: "Activity" }));
    const card = within(screen.getByRole("region", { name: "Activity" }));
    expect(await card.findByText("No activity yet.")).toBeTruthy();
    expect(card.queryByRole("heading", { level: 3 })).toBeNull();
  },
);

it("distinguishes canonical notice kinds, preserves source-marked rows and links executions", async () => {
  const test = setup([child("one", "running")]);
  const notices = [
    "Subagent message",
    "Subagent result",
    "Tool notification",
    "Tool result",
  ];
  const entries = notices.map((kind, i) => ({
    position: i,
    message_kind: "request",
    parts: [
      {
        kind: "user",
        text: `${kind} · Agent one · execution_id=exec-one-0 · running\nActual update`,
        metadata: {
          display: true,
          "a13n.steering-source": kind.startsWith("Tool")
            ? "tool_execution"
            : "async_subagent",
        },
      },
    ],
  })) as Schema<"TranscriptEntry">[];
  render(
    test.view(
      "root",
      <ConversationTranscript
        threadId="root"
        entries={entries}
        blocks={[]}
        localInputs={[]}
      />,
    ),
  );
  await waitFor(() =>
    expect(executionHeaders(entries[0].parts[0].text!)[0].kind).toBe(
      "Subagent message",
    ),
  );
  const summary = screen.getByText("4 background notices");
  await userEvent.click(summary);
  for (const kind of notices)
    expect(screen.getByText(kind, { exact: true })).toBeTruthy();
  await waitFor(() =>
    expect(screen.getAllByRole("button", { name: "Agent one" }).length).toBe(4),
  );
  await userEvent.click(
    screen.getAllByRole("button", { name: "Agent one" })[0],
  );
  expect(test.open).toHaveBeenCalled();
});
it("keeps root prose around a saved subagent result visible in an ordinary thread", async () => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const test = setup([child("one")]);
  const entries: Schema<"TranscriptEntry">[] = [
    {
      position: 0,
      message_kind: "request",
      parts: [{ kind: "user", text: "Review the change" }],
    },
    {
      position: 1,
      message_kind: "response",
      parts: [
        {
          kind: "assistant",
          text: "The remaining question is whether a retry preserves the input.",
        },
      ],
    },
    {
      position: 2,
      message_kind: "request",
      parts: [
        {
          kind: "user",
          text: "Subagent result · Agent one · execution_id=exec-one-0 · succeeded\nThe retry preserves the input.",
          metadata: { display: true, "a13n.steering-source": "async_subagent" },
        },
      ],
    },
    {
      position: 3,
      message_kind: "response",
      parts: [{ kind: "assistant", text: "The retry behavior is verified." }],
    },
  ];
  render(
    test.view(
      "root",
      <ConversationTranscript
        threadId="root"
        entries={entries}
        turns={[
          {
            turn_id: "review",
            input_position: 0,
            end_position: 4,
            final_position: 3,
            preview: "Review the change",
          },
        ]}
        blocks={[]}
        localInputs={[]}
      />,
    ),
  );
  const progress = screen.getByText(
    "The remaining question is whether a retry preserves the input.",
  );
  const final = screen.getByText("The retry behavior is verified.");
  const worked = screen.getByRole("button", {
    name: /Worked/,
    expanded: false,
  });
  expect(progress.compareDocumentPosition(worked)).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  expect(worked.compareDocumentPosition(final)).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  await userEvent.click(worked);
  const reader = screen.getByRole("region", { name: "Work log" });
  expect(within(reader).getByText("Subagent result")).toBeTruthy();
  expect(reader.contains(progress)).toBe(false);
  expect(reader.contains(final)).toBe(false);
});

it("opens a handed-off shell call from its single inline action before the activity list loads it", async () => {
  const test = setup([]);
  render(
    test.view(
      "root",
      <ToolActivity
        tools={[
          {
            id: "launch",
            name: "shell_exec",
            input: { command: "sleep 60" },
            result: {
              type: "tool_execution_receipt",
              execution_id: "exec-shell",
              tool_name: "shell_exec",
              status: "running",
            },
          },
        ]}
      />,
    ),
  );
  const action = screen.getByRole("button", { name: "Moved to background" });
  expect(screen.getAllByText("Moved to background")).toHaveLength(1);
  expect(action.closest('[data-slot="disclosure-heading"]')).toBeTruthy();
  await userEvent.click(action);
  expect(test.open).toHaveBeenCalledWith(
    expect.objectContaining({
      kind: "tool",
      id: "exec-shell",
      threadId: "root",
    }),
  );
});
it("opens the spawned child by mouse or keyboard without expanding the tool details", async () => {
  const test = setup([]);
  render(
    test.view(
      "root",
      <ToolCall
        tool={{
          id: "spawn",
          name: "spawn_subagent",
          input: { name: "Reviewer" },
          result: {
            thread_id: "child-one",
            execution_id: "exec-one",
            subagent_name: "Reviewer",
          },
        }}
      />,
    ),
  );
  const child = screen.getByRole("button", { name: "Reviewer" });
  const trigger = screen.getByRole("button", { name: /Start subagent/ });
  await userEvent.click(child);
  await userEvent.keyboard("{Enter}");
  expect(test.open).toHaveBeenCalledTimes(2);
  expect(test.open).toHaveBeenCalledWith(
    expect.objectContaining({
      kind: "child",
      id: "child-one",
      threadId: "root",
    }),
  );
  expect(trigger.getAttribute("aria-expanded")).toBe("false");
  await userEvent.click(trigger);
  expect(trigger.getAttribute("aria-expanded")).toBe("true");
});
it("links a retained-file notice from an earlier segment using its execution metadata", async () => {
  const test = setup([child("one", "running", 1)]);
  const read = test.GET.getMockImplementation()!;
  test.GET.mockImplementation(async (path, init) =>
    init?.params?.query?.execution_id === "exec-one-0"
      ? { data: { executions: [child("one", "succeeded", 0)], total: 1 } }
      : read(path, init),
  );
  const entries = [
    {
      position: 0,
      message_kind: "request",
      parts: [
        {
          kind: "user",
          text: "The submitted text is saved in a retained input file.",
          metadata: {
            display: true,
            "a13n.steering-source": "async_subagent",
            execution_ids: ["exec-one-0"],
          },
        },
      ],
    },
  ] as Schema<"TranscriptEntry">[];
  render(
    test.view(
      "root",
      <ConversationTranscript
        threadId="root"
        entries={entries}
        blocks={[]}
        localInputs={[]}
      />,
    ),
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "Agent one" }),
  );
  expect(test.open).toHaveBeenCalledWith(
    expect.objectContaining({ kind: "child", id: "one" }),
  );
});
it("labels parent inputs Main agent and unmarked child inputs User", () => {
  const test = setup([]);
  render(
    test.view(
      "root",
      <ChildInputLabels value={true}>
        <InputContent
          renderText={(text) => text}
          threadId="one"
          parts={[
            {
              kind: "user",
              text: "Parent task",
              metadata: { "a13n.steering-source": "parent_agent" },
            },
          ]}
        />
        <InputContent
          renderText={(text) => text}
          threadId="one"
          parts={[{ kind: "user", text: "Human steer" }]}
        />
      </ChildInputLabels>,
    ),
  );
  expect(screen.getByText("Main agent")).toBeTruthy();
  expect(screen.getByText("User")).toBeTruthy();
});

it("shows Cancel only for API-authorized tools and keeps Shell observations read-only", async () => {
  const tool = {
    execution_id: "exec-tool",
    tool_call_id: "call",
    thread_id: "root",
    run_id: "run",
    tool_name: "report",
    status: "running",
    foreground_released: true,
    created_at: "2026-11-12T00:00:00Z",
    available_actions: ["cancel"],
  } as Schema<"ToolExecutionView">;
  const test = setup(
    [],
    [
      tool,
      { ...tool, execution_id: "exec-uncontrolled", available_actions: [] },
    ],
  );
  (live.display as FocusDisplay).processes.result(
    "run",
    "shell_start",
    { command: "pnpm test --watch" },
    { process_id: "process-observed", status: { phase: "running" } },
  );
  render(test.view("root"));
  await userEvent.click(screen.getByRole("button", { name: "Activity" }));
  await screen.findByRole("button", { name: "Cancel execution" });
  expect(
    screen.getAllByRole("button", { name: "Cancel execution" }),
  ).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Stop subagent" })).toBeNull();
  expect(
    screen.getByRole("button", { name: /pnpm test --watch/ }),
  ).toBeTruthy();
});

it("closes the card when opening a resource in the narrow layout without fetching tool output per row", async () => {
  const test = setup(
    [],
    [
      {
        execution_id: "exec-tool",
        tool_call_id: "call-tool",
        tool_name: "shell_exec",
        foreground_released: true,
        status: "running",
        available_actions: ["cancel"],
      } as Schema<"ToolExecutionView">,
    ],
    true,
  );
  render(test.view("root"));
  await userEvent.click(screen.getByRole("button", { name: "Activity" }));
  await userEvent.click(
    await screen.findByRole("button", { name: /^pnpm test/ }),
  );
  expect(test.open).toHaveBeenCalled();
  expect(screen.queryByRole("region", { name: "Activity" })).toBeNull();
  expect(test.GET.mock.calls.some(([path]) => path.endsWith("/output"))).toBe(
    false,
  );
});
it("makes the child record read-only and keeps an accepted Stop pending until terminal", async () => {
  const records = [child("one", "running")];
  const test = setup(records);
  render(
    test.view(
      "root",
      <BackgroundPanel
        target={{
          kind: "child",
          threadId: "root",
          id: "one",
          title: "Agent one",
        }}
      />,
    ),
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "Stop subagent" }),
  );
  expect(await screen.findByRole("button", { name: "Stopping…" })).toBeTruthy();
  expect(screen.queryByRole("textbox")).toBeNull();
  records[0] = {
    ...records[0],
    persisted_status: "cancelled",
    available_actions: [],
    updated_at: "2026-11-12T00:00:02Z",
  };
  await act(async () => {
    await test.query.invalidateQueries({
      queryKey: ["thread", "root", "children"],
    });
  });
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Stopping…" })).toBeNull(),
  );
  expect(screen.getByRole("img", { name: "Cancelled" })).toBeTruthy();
});

it("reads the terminal child checkpoint when its head settles after a running record", async () => {
  const running = child("one", "running");
  const children = [running];
  const test = setup(children);
  const read = test.GET.getMockImplementation()!;
  test.GET.mockImplementation(async (path: string) => {
    const terminal = children[0].persisted_status === "succeeded";
    const continuation_id = terminal
      ? "terminal-checkpoint"
      : "request-checkpoint";
    if (path === "/api/threads/{thread_id}")
      return {
        data: {
          thread: {
            thread_id: "one",
            configuration: { agent_source: { kind: "live" } },
          },
          continuation_id,
        },
      };
    if (path.endsWith("/display"))
      return {
        data: displayFixture({
          continuation_id,
          entries: [
            {
              position: 0,
              message_kind: "response",
              parts: [
                {
                  kind: "assistant",
                  text: terminal
                    ? "Final child report"
                    : "Partial child report",
                },
              ],
            },
          ],
          turns: [],
          total: 1,
        }),
      };
    return read(path);
  });
  render(
    test.view(
      "root",
      <BackgroundPanel
        target={{
          kind: "child",
          threadId: "root",
          id: "one",
          title: "Agent one",
        }}
      />,
    ),
  );
  await screen.findByText("Partial child report");
  children[0] = {
    ...running,
    persisted_status: "succeeded",
    local_status: "unavailable",
    updated_at: "2026-11-12T00:00:02Z",
  };
  await act(async () => {
    await test.query.invalidateQueries({
      queryKey: ["thread", "root", "children"],
    });
  });
  await screen.findByText("Final child report");
  expect(screen.queryByText("Partial child report")).toBeNull();
});

it.each(["wheel", "ArrowUp", "PageUp", "Home"])(
  "loads earlier child messages without detaching on a short reader (%s)",
  async (gesture) => {
    const children = [child("one", "running")];
    const test = setup(children);
    const original = test.GET.getMockImplementation()!;
    const earlier = vi.fn();
    test.GET.mockImplementation(async (path, init) => {
      const complete = children[0].persisted_status === "succeeded";
      const continuation_id = complete ? "C1" : "C0";
      if (path === "/api/threads/{thread_id}")
        return { data: { thread: { thread_id: "one" }, continuation_id } };
      if (!path.endsWith("/display")) return original(path, init);
      const query = init?.params?.query;
      if (query?.cursor) earlier(query);
      const [id, ordinal, text] = query?.cursor
        ? (["older", 1, "Earlier child report"] as const)
        : complete
          ? (["final", 3, "New child checkpoint"] as const)
          : (["current", 2, "Current child report"] as const);
      return {
        data: {
          continuation_id,
          items: [
            displayItem(id, ordinal, "text_message", {
              role: "assistant",
              text,
            }),
          ],
          turns: [],
          earlier_cursor: !complete && !query?.cursor ? "older" : null,
        },
      };
    });
    const page = render(
      test.view(
        "root",
        <BackgroundPanel
          target={{
            kind: "child",
            threadId: "root",
            id: "one",
            title: "Agent one",
          }}
        />,
      ),
    );
    const reader = await waitFor(() => {
      const element = page.container.querySelector<HTMLElement>(
        "[data-execution-reader]",
      );
      expect(element).not.toBeNull();
      return element!;
    });
    let height = 1400;
    Object.defineProperties(reader, {
      clientHeight: { value: 600 },
      scrollHeight: { get: () => height },
    });
    await screen.findByText("Current child report");
    await screen.findByRole("button", { name: "Show more" });
    expect(earlier).not.toHaveBeenCalled();
    height = 600;
    reader.scrollTop = 0;
    if (gesture === "wheel") fireEvent.wheel(reader, { deltaY: -20 });
    else fireEvent.keyDown(reader, { key: gesture });
    await screen.findByText("Earlier child report");
    expect(earlier).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ cursor: "older", window: "conversation" }),
    );
    children[0] = { ...child("one"), updated_at: "2026-11-12T00:00:02Z" };
    await act(() =>
      test.query.invalidateQueries({
        queryKey: ["thread", "root", "children"],
      }),
    );
    await screen.findByText("New child checkpoint");
    expect(screen.queryByRole("button", { name: "New output" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
  },
);

it("keeps the exact child reading position through completion and lets the reader return to latest", async () => {
  let resize!: () => void;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private callback: ResizeObserverCallback) {}
      observe(element: HTMLElement) {
        if (element.parentElement?.hasAttribute("data-execution-reader"))
          resize = () => this.callback([], this);
      }
      unobserve() {}
      disconnect() {}
    },
  );
  let mediaHeight = 0;
  vi.stubGlobal("CSS", { escape: (text: string) => text });
  const running = child("one", "running");
  const children = [running];
  const test = setup(children);
  const read = test.GET.getMockImplementation()!;
  const requested = vi.fn();
  const item = (id: string, ordinal: number, text: string) =>
    displayItem(id, ordinal, "text_message", { role: "assistant", text });
  const anchor = item("child-anchor", 10, "Reading the child report");
  test.GET.mockImplementation(async (path, init) => {
    const completion = children[0].persisted_status === "succeeded";
    const continuation_id = completion ? "C1" : "C0";
    if (path === "/api/threads/{thread_id}")
      return {
        data: {
          thread: {
            thread_id: "one",
            configuration: { agent_source: { kind: "live" } },
          },
          continuation_id,
        },
      };
    if (!path.endsWith("/display")) return read(path, init);
    const query = init?.params?.query;
    requested(query);
    return {
      data: {
        continuation_id,
        turns: [],
        items: query?.cursor
          ? [item("child-progress", 15, "Later child progress")]
          : !completion || query?.item_id
            ? [anchor]
            : [item("child-final", 20, "Final child report")],
        later_cursor: query?.item_id ? "newer" : query?.cursor ? "final" : null,
      },
    };
  });
  render(
    test.view(
      "root",
      <BackgroundPanel
        target={{
          kind: "child",
          threadId: "root",
          id: "one",
          title: "Agent one",
        }}
      />,
    ),
  );
  const reader = (
    await screen.findByText("Reading the child report")
  ).closest<HTMLElement>(".a13n-scrollbar")!;
  Object.defineProperties(reader, {
    clientHeight: { value: 600 },
    scrollHeight: { value: 1400 },
  });
  reader.scrollTop = 800;
  fireEvent.scroll(reader);
  const getRect = HTMLElement.prototype.getBoundingClientRect;
  const rect = vi
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockImplementation(function (this: HTMLElement) {
      if (this.dataset.readingItem === "child-anchor") {
        const rowTop = children[0].persisted_status === "succeeded" ? 640 : 520;
        return new DOMRect(
          0,
          rowTop + mediaHeight - reader.scrollTop,
          500,
          100,
        );
      }
      return getRect.call(this);
    });
  try {
    fireEvent.wheel(reader, { deltaY: -300 });
    reader.scrollTop = 500;
    fireEvent.scroll(reader);
    children[0] = { ...child("one"), updated_at: "2026-11-12T00:00:02Z" };
    await act(async () => {
      await test.query.invalidateQueries({
        queryKey: ["thread", "root", "children"],
      });
    });
    const loadNewer = await screen.findByRole("button", { name: "Load newer" });
    expect(requested).toHaveBeenCalledWith({
      continuation_id: "C1",
      item_id: "child-anchor",
      ordinal: 10,
      window: "conversation",
    });
    expect(screen.getByText("Reading the child report")).toBeTruthy();
    expect(reader.scrollTop).toBe(620);
    mediaHeight = 50;
    resize();
    expect(reader.scrollTop).toBe(670);
    fireEvent.click(loadNewer);
    await screen.findByText("Later child progress");
    expect(reader.scrollTop).toBe(670);
    fireEvent.click(screen.getByRole("button", { name: "Back to latest" }));
    await screen.findByText("Final child report");
    expect(reader.scrollTop).toBe(800);
  } finally {
    rect.mockRestore();
  }
});

it("shares server tool cancellation progress across the card, history and item header", async () => {
  const tools = [
    {
      execution_id: "exec-tool",
      thread_id: "root",
      tool_call_id: "call-tool",
      tool_name: "shell_exec",
      foreground_released: true,
      status: "running",
      cancel_requested: false,
      available_actions: ["cancel"],
    } as Schema<"ToolExecutionView">,
  ];
  const test = setup([], tools);
  test.POST.mockImplementation(async () => {
    tools[0] = { ...tools[0], cancel_requested: true };
    return { data: tools[0] };
  });
  render(
    test.view(
      "root",
      <>
        <BackgroundPanel
          target={{
            kind: "tools",
            id: "root",
            threadId: "root",
            title: "Tool calls",
          }}
        />
        <BackgroundPanel
          target={{
            kind: "tool",
            id: "exec-tool",
            threadId: "root",
            title: "Shell",
          }}
        />
      </>,
    ),
  );
  await userEvent.click(screen.getByRole("button", { name: "Activity" }));
  await userEvent.click(
    (await screen.findAllByRole("button", { name: "Cancel execution" }))[0],
  );
  await waitFor(() =>
    expect(screen.getAllByRole("button", { name: "Stopping…" })).toHaveLength(
      3,
    ),
  );
  tools[0] = { ...tools[0], status: "cancelled", available_actions: [] };
  await act(async () => {
    await test.query.invalidateQueries({
      queryKey: ["thread", "root", "tool-executions"],
    });
  });
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Stopping…" })).toBeNull(),
  );
  expect(
    screen.getAllByRole("img", { name: "Cancelled" }).length,
  ).toBeGreaterThan(0);
});

it("retries the failed child detail before loading the transcript", async () => {
  const test = setup([child("one", "running")]);
  const read = test.GET.getMockImplementation()!;
  let fail = true;
  test.GET.mockImplementation(async (path, options) => {
    if (
      path === "/api/threads/{thread_id}" &&
      (options?.params as { path?: { thread_id: string } })?.path?.thread_id ===
        "one" &&
      fail
    )
      throw new Error("Child detail unavailable");
    return read(path, options);
  });
  render(
    test.view(
      "root",
      <BackgroundPanel
        target={{
          kind: "child",
          threadId: "root",
          id: "one",
          title: "Agent one",
        }}
      />,
    ),
  );
  await screen.findByText("Child detail unavailable");
  expect(screen.queryByText("Loading subagent conversation…")).toBeNull();
  fail = false;
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(screen.queryByText("Child detail unavailable")).toBeNull(),
  );
  await waitFor(() =>
    expect(
      test.GET.mock.calls.some(
        ([path, options]) =>
          path.endsWith("/display") &&
          (options?.params as { path?: { thread_id: string } })?.path
            ?.thread_id === "one",
      ),
    ).toBe(true),
  );
});

it.each([false, true])(
  "fills a child reader when the latest page is only a folded Work log (failure=%s)",
  async (fail) => {
    const test = setup([child("one")]);
    const initial = test.GET.getMockImplementation()!;
    let failures = fail ? 1 : 0;
    let earlierReads = 0;
    const getHeight = vi
      .spyOn(HTMLElement.prototype, "clientHeight", "get")
      .mockReturnValue(360);
    const getScrollHeight = vi
      .spyOn(HTMLElement.prototype, "scrollHeight", "get")
      .mockImplementation(function (this: HTMLElement) {
        return this.textContent?.includes("Earlier child output") ? 720 : 360;
      });
    test.GET.mockImplementation(async (path, options) => {
      if (!path.endsWith("/display")) return initial(path, options);
      const cursor = options?.params?.query?.cursor;
      if (cursor) earlierReads++;
      if (cursor && failures-- > 0)
        throw new Error("Earlier child output unavailable");
      return {
        data: displayFixture({
          continuation_id: "child-source",
          next_cursor: cursor ? null : "earlier",
          turns: cursor
            ? []
            : [
                {
                  turn_id: "child-turn",
                  input_position: 1,
                  end_position: 65,
                  preview: "Child input",
                },
              ],
          entries: cursor
            ? [
                {
                  position: 0,
                  message_kind: "response",
                  parts: [{ kind: "assistant", text: "Earlier child output" }],
                },
              ]
            : Array.from({ length: 64 }, (_, index) => ({
                position: index + 1,
                message_kind: "response",
                parts: [{ kind: "thinking", text: `Thought ${index}` }],
              })),
        }),
      };
    });
    try {
      render(
        test.view(
          "root",
          <BackgroundPanel
            target={{
              kind: "child",
              threadId: "root",
              id: "one",
              title: "Agent one",
            }}
          />,
        ),
      );
      if (fail) {
        const retry = await screen.findByRole("button", {
          name: "Retry loading earlier messages",
        });
        expect(earlierReads).toBe(1);
        await act(async () => {});
        expect(earlierReads).toBe(1);
        await userEvent.click(retry);
      }
      await screen.findByText("Earlier child output");
      expect(earlierReads).toBe(fail ? 2 : 1);
    } finally {
      getHeight.mockRestore();
      getScrollHeight.mockRestore();
    }
  },
);
