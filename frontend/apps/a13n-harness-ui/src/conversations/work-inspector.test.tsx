// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { GuestAccessContext, TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { FocusDisplay } from "./stream";
import { WorkInspector } from "./work-inspector";
import inspectorStyles from "./work-inspector.module.css";
import { Child } from "./details";
import { ToolExecutions } from "./tool-executions";
import { refreshThread } from "./refresh";
import { ChildControlsProvider } from "./child-controls";
import { DebugProvider } from "../shell/debug";

afterEach(cleanup);
const task = {
  task_id: "task-one",
  version: 1,
  subject: "Check output",
  status: "pending",
} satisfies Schema<"TaskView">;
function harness(GET: ReturnType<typeof vi.fn>, POST = vi.fn()) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queries}>
      <TransportContext
        value={{ client: { GET, POST } } as unknown as Transport}
      >
        <DebugProvider>
          <ChildControlsProvider>{children}</ChildControlsProvider>
        </DebugProvider>
      </TransportContext>
    </QueryClientProvider>
  );
  return { wrapper, queries };
}
it("observes closed badges and lazily reads current tasks and notes across Runs", async () => {
  let run = "run-one";
  const active = {
    ...task,
    status: "in_progress",
    active_form: "Checking output",
    blocked_by: ["task-before"],
    blocks: ["task-after"],
  };
  const GET = vi.fn(
    async (
      _path: string,
      options: { params: { query: { include: string[] } } },
    ) => ({
      data: _path.endsWith("/tool-executions")
        ? []
        : _path === "/api/threads/{thread_id}"
          ? {
              thread: {
                thread_id: "root",
                configuration: { agent_source: { kind: "live" } },
              },
            }
          : {
              thread_id: "root",
              epoch: "epoch",
              sequence: 1,
              run_id: run,
              revision: 1,
              source: "live",
              tasks: {
                total: 2,
                completed: 1,
                active,
                page: options.params.query.include.includes("tasks")
                  ? {
                      tasks: [
                        active,
                        { ...task, task_id: "done", status: "completed" },
                      ],
                    }
                  : null,
              },
              notes: {
                total: 3,
                page: options.params.query.include.includes("notes")
                  ? {
                      notes: [
                        { key: "Decision", value: "Keep the user's draft" },
                      ],
                      omitted: 2,
                    }
                  : null,
              },
              children: { running: 1, succeeded: 4, active: 1 },
            },
    }),
  );
  const setup = harness(GET);
  const view = render(<WorkInspector threadId="root" />, setup);
  await screen.findByText("1/2");
  expect(screen.queryByText(/Work observation.*unavailable/)).toBeNull();
  expect(
    screen.getByRole("button", { name: "Inspect tasks" }).textContent,
  ).toContain("1/2");
  expect(
    screen.getByRole("button", { name: "Inspect notes" }).textContent,
  ).toContain("3");
  expect(
    screen.queryByRole("button", { name: "Inspect subagents" }),
  ).toBeNull();
  expect(
    GET.mock.calls
      .filter(([path]) => !path.endsWith("/tool-executions"))
      .every(([, options]) => options.params.query.include.length === 0),
  ).toBe(true);
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Inspect tasks" }),
  );
  await screen.findAllByText("Task outside this list");
  expect(screen.queryByText("task-before")).toBeNull();
  const summary = screen
    .getAllByText("Checking output")
    .find((element) => element.tagName === "SUMMARY")!;
  fireEvent.click(summary);
  fireEvent.keyDown(window, {
    code: "KeyD",
    ctrlKey: true,
    metaKey: true,
    altKey: true,
  });
  expect(screen.getByText("task-before")).toBeTruthy();
  expect(screen.getByText("task-after")).toBeTruthy();
  fireEvent.keyDown(window, {
    code: "KeyD",
    ctrlKey: true,
    metaKey: true,
    altKey: true,
  });
  await user.click(screen.getByRole("button", { name: "Close activity" }));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Inspect tasks" }),
    ),
  );
  await user.click(screen.getByRole("button", { name: "Inspect notes" }));
  await screen.findByText("Decision");
  await user.hover(screen.getByRole("button", { name: "About activity" }));
  expect(await screen.findByText(/Not saved yet/)).toBeTruthy();
  expect(screen.getByText("2 notes omitted by the server.")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Close activity" }));
  run = "run-two";
  refreshThread(setup.queries, "root", "lifecycle");
  view.rerender(<WorkInspector threadId="root" />);
  await waitFor(() =>
    expect(
      setup.queries.getQueryData<Schema<"ThreadWork">>([
        "thread",
        "root",
        "work",
        "summary",
      ])?.run_id,
    ).toBe("run-two"),
  );
  expect(screen.queryByText("Checking output")).toBeNull();
});
it("opens overflow views by keyboard and restores focus (guest: false)", async () => {
  const GET = vi.fn(
    async (
      _path: string,
      options: { params: { query: { include: string[] } } },
    ) => ({
      data: _path.endsWith("/tool-executions")
        ? []
        : _path === "/api/threads/{thread_id}"
          ? {
              thread: {
                thread_id: "root",
                configuration: { agent_source: { kind: "live" } },
              },
            }
          : {
              thread_id: "root",
              epoch: "epoch",
              revision: 1,
              source: "saved",
              tasks: { total: 0 },
              notes: {
                total: 1,
                page: options.params.query.include.includes("notes")
                  ? { notes: [{ key: "Decision", value: "Keep the draft" }] }
                  : null,
              },
              children: { active: 0, succeeded: 5 },
            },
    }),
  );
  render(
    <GuestAccessContext value={null}>
      <WorkInspector threadId="root" />
    </GuestAccessContext>,
    harness(GET),
  );
  const user = userEvent.setup();
  const more = screen.getByRole("button", { name: "More activity" });
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Inspect notes" }).textContent,
    ).toContain("1"),
  );
  expect(
    screen.queryByRole("button", { name: "Inspect subagents" }),
  ).toBeNull();
  expect(more.textContent).toBe("");
  expect(GET).toHaveBeenCalledTimes(1);
  more.focus();
  await user.keyboard("{Enter}");
  await screen.findByRole("menuitem", { name: /Notes/ });

  await user.keyboard("{Home}{ArrowDown}{Enter}");
  await screen.findByText("Decision");
  expect(
    screen
      .getByRole("button", { name: "Inspect notes" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  expect(
    GET.mock.calls
      .filter(([path]) => path.endsWith("/work"))
      .some(([, options]) => options.params.query.include.includes("tasks")),
  ).toBe(false);

  await user.keyboard("{Escape}");
  await waitFor(() => expect(document.activeElement).toBe(more));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("updates an open child's actual observed output and fetches saved output separately", async () => {
  const GET = vi.fn(async (path: string) => ({
    data: path.endsWith("/saved-output")
      ? { outputs: [] }
      : { title: "Execution record", value: {} },
  }));
  const child = {
    execution_id: "exec-one",
    root_thread_id: "root",
    parent_thread_id: "root",
    child_thread_id: "child",
    child_run_id: "run-child",
    subagent_name: "Explorer",
    persisted_status: "running",
    local_status: "active",
    segment_index: 0,
    created_at: "2026-09-14T00:00:00Z",
    activity: { sequence: 1, output_preview: "Earlier snapshot" },
    available_actions: [],
  } as unknown as Schema<"ChildExecutionView">;
  const live = new FocusDisplay();
  live.blocks.set("text", {
    id: "text",
    kind: "assistant",
    text: "Investigating",
  });
  const { wrapper, queries } = harness(GET);
  const view = render(<Child child={child} live={live} reconcile={vi.fn()} />, {
    wrapper,
  });
  fireEvent.click(screen.getByText("Explorer - running"));
  await screen.findByText("Investigating");
  expect(screen.getByText("Current observed output")).toBeTruthy();
  await waitFor(() =>
    expect(
      GET.mock.calls.some(([path]) => path.endsWith("/saved-output")),
    ).toBe(true),
  );
  live.blocks.set("text", {
    id: "text",
    kind: "assistant",
    text: "Investigating the realtime details",
  });
  view.rerender(<Child child={child} live={live} reconcile={vi.fn()} />);
  expect(screen.getByText("Investigating the realtime details")).toBeTruthy();
  await waitFor(() =>
    expect(
      GET.mock.calls.filter(([path]) => path.endsWith("/saved-output")),
    ).toHaveLength(1),
  );
  await queries.invalidateQueries({ queryKey: ["child-saved-output"] });
  await waitFor(() =>
    expect(
      GET.mock.calls.filter(([path]) => path.endsWith("/saved-output")),
    ).toHaveLength(2),
  );
  expect(screen.queryByRole("button", { name: "Stop subagent" })).toBeNull();
});

it("retains pending and unknown child controls when inspection unmounts and reopens", async () => {
  let reject!: (error: Error) => void;
  const POST = vi.fn(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail;
      }),
  );
  const GET = vi.fn(async () => ({ data: { outputs: [] } }));
  const { wrapper } = harness(GET, POST);
  const child = {
    execution_id: "control-one",
    root_thread_id: "root",
    parent_thread_id: "root",
    subagent_name: "Worker",
    persisted_status: "running",
    local_status: "active",
    created_at: "2026-09-14T00:00:00Z",
    activity: {},
    available_actions: ["steer", "cancel"],
  } as Schema<"ChildExecutionView">;
  const view = render(<Child child={child} reconcile={vi.fn()} />, { wrapper });
  fireEvent.click(screen.getByText("Worker - running"));
  expect(screen.queryByRole("textbox")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Stop subagent" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  expect(POST.mock.calls[0]).toEqual([
    "/api/threads/{thread_id}/children/{execution_id}/cancel",
    { params: { path: { thread_id: "root", execution_id: "control-one" } } },
  ]);
  view.rerender(<div>Closed</div>);
  view.rerender(<Child child={child} reconcile={vi.fn()} />);
  fireEvent.click(screen.getByText("Worker - running"));
  expect(
    (
      (await screen.findByRole("button", {
        name: "Stopping…",
      })) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  reject(new TypeError("Acknowledgement lost"));
  await screen.findByText(/confirm delivery/);
  expect(
    (
      (await screen.findByRole("button", {
        name: "Stop subagent",
      })) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
});

it("inspects retained tools without consuming results and cancels the exact child execution", async () => {
  let item = {
    execution_id: "tool-one",
    thread_id: "child",
    run_id: "run-one",
    tool_call_id: "call-one",
    tool_name: "lookup",
    status: "running",
    created_at: "2026-10-20T00:00:00Z",
    available_actions: ["cancel"],
  } as Schema<"ToolExecutionView">;
  const GET = vi.fn(async () => ({ data: [item] }));
  const POST = vi.fn(async () => ({ data: item }));
  const setup = harness(GET, POST);
  render(<ToolExecutions threadId="child" rootThreadId="root" />, setup);
  fireEvent.click(await screen.findByText("lookup"));
  expect(screen.getByText("Not available")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel execution" }));
  await screen.findByText(/Cancellation requested/);
  expect(POST).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/tool-executions/{execution_id}/cancel",
    {
      params: { path: { thread_id: "child", execution_id: "tool-one" } },
    },
  );
  item = {
    ...item,
    status: "succeeded",
    result_available: true,
    available_actions: [],
  };
  refreshThread(setup.queries, "root", "checkpoint");
  await screen.findByText("Available to agent");
  expect(screen.queryByRole("button", { name: "Cancel execution" })).toBeNull();
  expect(POST).toHaveBeenCalledOnce();
  expect(GET.mock.calls.length).toBeGreaterThan(1);
});

it("places Goal status after composer identity on the same row and keeps single-open inspection with Activity", async () => {
  const GET = vi.fn(
    async (
      _path: string,
      options: { params: { query: { include: string[] } } },
    ) => ({
      data: _path.endsWith("/tool-executions")
        ? []
        : {
            thread_id: "root",
            epoch: "epoch",
            revision: 1,
            source: "live",
            tasks: {
              total: 1,
              completed: 0,
              page: options.params.query.include.includes("tasks")
                ? { tasks: [task] }
                : null,
            },
            notes: { total: 0, page: null },
            children: { active: 0, succeeded: 0 },
          },
    }),
  );
  const goal: Schema<"GoalView"> = {
    objective: "Verify composer strip alignment",
    status: "working",
    iteration: 0,
    max_iterations: 10,
  };
  const setup = harness(GET);
  const view = render(
    <WorkInspector
      threadId="root"
      composerIdentity={<span>Coordinator</span>}
      goal={goal}
      activity={{ state: "running" }}
      status={<span>0.1k $0.01</span>}
    />,
    setup,
  );

  const strip = screen.getByLabelText("Work inspection");
  expect(strip.children).toHaveLength(1);

  const identity = screen.getByText("Coordinator");
  const goalButton = screen.getByRole("button", {
    name: "Inspect Goal: Working",
  });
  const tasksButton = screen.getByRole("button", { name: "Inspect tasks" });
  const status = screen.getByText("0.1k $0.01").parentElement!;

  const row = identity.parentElement!;
  expect(goalButton.parentElement).toBe(row);
  expect(tasksButton.parentElement).toBe(row);
  expect(status.parentElement).toBe(row);
  expect(
    Boolean(
      identity.compareDocumentPosition(goalButton) &
      Node.DOCUMENT_POSITION_FOLLOWING,
    ),
  ).toBe(true);
  expect(
    Boolean(
      goalButton.compareDocumentPosition(tasksButton) &
      Node.DOCUMENT_POSITION_FOLLOWING,
    ),
  ).toBe(true);
  expect(goalButton.classList.contains(inspectorStyles.goal)).toBe(true);
  expect(goalButton.classList.contains(inspectorStyles.shortcut)).toBe(false);
  expect(tasksButton.classList.contains(inspectorStyles.shortcut)).toBe(true);

  const user = userEvent.setup();
  await user.click(goalButton);
  expect(
    await screen.findByText("Verify composer strip alignment"),
  ).toBeTruthy();

  await user.click(tasksButton);
  await screen.findByRole("dialog");
  await waitFor(() =>
    expect(screen.queryByText("Verify composer strip alignment")).toBeNull(),
  );

  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(tasksButton));

  await user.click(goalButton);
  expect(
    await screen.findByText("Verify composer strip alignment"),
  ).toBeTruthy();
  await user.keyboard("{Escape}");
  await waitFor(() =>
    expect(screen.queryByText("Verify composer strip alignment")).toBeNull(),
  );
  await waitFor(() => expect(document.activeElement).toBe(goalButton));

  await user.click(goalButton);
  expect(
    await screen.findByText("Verify composer strip alignment"),
  ).toBeTruthy();
  view.rerender(
    <WorkInspector
      threadId="root"
      composerIdentity={<span>Coordinator</span>}
      goal={null}
      status={<span>0.1k $0.01</span>}
    />,
  );
  await waitFor(() =>
    expect(screen.queryByText("Verify composer strip alignment")).toBeNull(),
  );
  expect(screen.getByText("Coordinator").parentElement).toBe(row);
});

it.each([false, true])(
  "shows paused follow-up without exposing End Goal to guests (%s)",
  async (guest) => {
    const end = vi.fn();
    const goal: Schema<"GoalView"> = {
      objective: "Review the smoke test",
      status: "waiting",
      iteration: 0,
      max_iterations: 5,
    };
    render(
      <GuestAccessContext
        value={
          guest
            ? ({ grant: {} } as NonNullable<
                React.ComponentProps<typeof GuestAccessContext>["value"]
              >)
            : null
        }
      >
        <WorkInspector
          threadId="root"
          goal={goal}
          autoFollowup={false}
          onCancelGoal={end}
        />
      </GuestAccessContext>,
      harness(vi.fn().mockResolvedValue({ data: undefined })),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Inspect Goal: Waiting for workers" }),
    );
    expect(
      await screen.findByText(
        "Automatic follow-up is paused. Send a message to continue, or wait for a worker report.",
      ),
    ).toBeTruthy();
    const button = screen.queryByRole("button", { name: "End Goal" });
    if (guest) {
      expect(button).toBeNull();
    } else {
      fireEvent.click(button!);
      expect(end).toHaveBeenCalledOnce();
    }
  },
);
