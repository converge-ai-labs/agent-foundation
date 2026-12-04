import { conversationKeys } from "../api";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createClient, type Client } from "../../../service-client";
import type { Schema } from "../../../shared/api";
import type { Resubmission } from "../resubmit";
import { fixtureRun, fixtureSession, fixtureThread } from "./fixture";
import type { ComponentProps } from "react";
import { RealtimeCallProvider } from "../realtime";
import { RunDock, ThreadDock } from "./run-dock";

let client: Client;
let denied: string[] = [];
vi.mock("../../../auth/context", () => ({
  useClient: () => client,
  useAuth: () => ({ data: { user: { value: { id: "user" } } } }),
}));
vi.mock("../../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "workspace" },
    basePath: "/workspace/design",
    can: (action: string) => !denied.includes(action),
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
beforeEach(() => {
  denied = [];
});
afterEach(() => {
  cleanup();
  client.close();
});
const run = fixtureRun({
  id: "run",
  session_id: "session",
  thread_id: "thread",
  agent_id: "agent",
});
const entry = (id: string, text: string, fields = {}) => ({
  id,
  thread_id: "thread",
  kind: "message",
  delivery: "next_run",
  status: "pending",
  position: 1,
  input: { content: [{ type: "text", text }] },
  agent_id: "agent",
  agent_revision_id: null,
  assigned_run_id: null,
  child_run_id: null,
  origin_run_id: null,
  options: {},
  principal_id: "usr_1",
  failure: null,
  incorporated_checkpoint_seq: null,
  created_at: "2026-09-18T00:00:00Z",
  finished_at: null,
  ...fields,
});
function Location() {
  return <output data-testid="location">{useLocation().pathname}</output>;
}

function mount({
  status = "completed",
  historical = false,
  realtime = false,
  realtimePending,
  runOverrides,
  origin = "new",
  reject = false,
  loseAcknowledgement = false,
  resubmit,
  question = false,
  search = "",
  consoleStarted = true,
  analysis = false,
}: {
  status?: Schema["RunStatus"];
  historical?: boolean;
  realtime?: boolean;
  realtimePending?: Promise<void>;
  runOverrides?: Partial<Schema["RunView"]>;
  origin?: Schema["ThreadView"]["origin"];
  reject?: boolean;
  loseAcknowledgement?: boolean;
  resubmit?: Resubmission;
  question?: boolean;
  search?: string;
  consoleStarted?: boolean;
  analysis?: boolean;
} = {}) {
  const posts: { path: string; body: unknown; key: string | null }[] = [];
  const reads: string[] = [];
  const active = status === "running" || status === "accepted";
  let current = fixtureRun({
    ...run,
    ...runOverrides,
    status,
    finding_analysis_id: analysis ? "fan_analysis" : null,
    ...(status === "waiting"
      ? {
          wait_reason: question ? "call" : "approval",
          pending: {
            approvals: question
              ? []
              : [
                  {
                    tool_call_id: "call",
                    tool_name: "shell",
                    arguments: { command: "ls" },
                    presentation: null,
                  },
                ],
            calls: question
              ? [
                  {
                    tool_call_id: "call",
                    tool_name: "ask_user_question",
                    arguments: { command: "ls" },
                    presentation: null,
                  },
                ]
              : [],
          },
        }
      : {}),
  });
  const thread = fixtureThread({
    id: "thread",
    session_id: "session",
    origin,
    current_run_id: active ? "run" : null,
    last_run_id: historical ? "later" : "run",
  });
  let steered = false;
  // A resumed Run is current, so a later message joins it instead.
  let resumed = false;
  client = createClient({
    baseUrl: "https://service.example",
    auth: { type: "session", csrfToken: "csrf" },
    fetch: async (input, init) => {
      const req = new Request(input, init),
        path = new URL(req.url).pathname;
      if (path.endsWith("/sessions/session"))
        return Response.json(
          fixtureSession({
            id: "session",
            labels: consoleStarted ? { "a13n.console": "debug" } : {},
          }),
        );
      if (req.method === "POST") {
        const text = await req.text();
        posts.push({
          path,
          body: text ? JSON.parse(text) : null,
          key: req.headers.get("Idempotency-Key"),
        });
        if (loseAcknowledgement) throw new TypeError("Lost acknowledgement");
        if (reject)
          return Response.json(
            {
              error: {
                code: "thread_conflict",
                message: "Run changed. Try again.",
              },
            },
            { status: 409 },
          );
        if (path.endsWith("/resume")) {
          resumed = true;
          return Response.json(
            fixtureRun({ ...run, id: "resumed", status: "accepted" }),
            { status: 201 },
          );
        }
        if (path.endsWith("/inbox")) {
          steered =
            current.status === "running" || current.status === "accepted";
          return Response.json(
            {
              thread,
              entry: entry("inb_new", "Sent", { delivery: "steer" }),
              run:
                steered || resumed
                  ? null
                  : fixtureRun({ ...run, id: "next", status: "accepted" }),
            },
            { status: 201 },
          );
        }
        return Response.json(current);
      }
      if (path.endsWith("/realtime")) {
        await realtimePending;
        return Response.json({
          realtime,
          can_start: realtime,
          accepts_text: true,
        });
      }
      reads.push(path);
      if (path.endsWith("/environments")) return Response.json({ items: [] });
      if (
        [
          "/agents",
          "/models",
          "/model-providers",
          "/provider-types/model",
        ].some((suffix) => path.endsWith(suffix))
      )
        return Response.json({ items: [], next_cursor: null });
      if (path.endsWith("/inbox"))
        return Response.json({
          items: [entry("inb_queued", "Queued test")],
          next_cursor: null,
        });
      // The Thread changed: its guidance entry reports where it went.
      if (path.endsWith("/inbox/inb_new"))
        return Response.json(
          entry("inb_new", "Sent", {
            delivery: "steer",
            ...(steered ? { status: "consumed", assigned_run_id: "run" } : {}),
          }),
        );
      return Response.json(current);
    },
  });
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  cache.setQueryData(
    conversationKeys("workspace").session("session"),
    fixtureSession({
      id: "session",
      labels: consoleStarted ? { "a13n.console": "debug" } : {},
    }),
  );
  const tree = (selected: Schema["ThreadView"]) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={[`/${search}`]}>
        <RealtimeCallProvider>
          <TestDock run={current} thread={selected} resubmit={resubmit} />
        </RealtimeCallProvider>
        <Location />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const result = render(tree(thread));
  return Object.assign(posts, {
    reads,
    finishRun: () => {
      current = { ...current, status: "completed" };
      result.rerender(tree({ ...thread, current_run_id: null }));
    },
    changeThread: (changes: Partial<Schema["ThreadView"]>) =>
      result.rerender(tree({ ...thread, ...changes })),
  });
}
it("shows managed Analysis controls without conversation input and can stop active work", async () => {
  const posts = mount({ status: "running", analysis: true });
  await screen.findByText("Analysis results and controls");
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  expect(screen.queryByText("Queued test")).toBeNull();
  expect(
    screen.getByRole("link", { name: "Analysis history" }).getAttribute("href"),
  ).toContain("findings?tab=history&analysis=fan_analysis");
  expect(
    screen.getByRole("link", { name: "Analyze traces" }).getAttribute("href"),
  ).toContain("findings?analyze=1");
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]?.path).toBe("/api/v1/runs/run/cancel");
});

it("keeps managed Analysis read-only when running is denied", async () => {
  denied = ["run"];
  mount({ analysis: true });
  await screen.findByText("Analysis results and controls");
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Analyze traces" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
});

it("continues the completed head with a next-run message and navigates to its Run", async () => {
  const posts = mount();
  await waitFor(() =>
    expect(
      screen.getByRole("textbox", { name: "Message" }).closest("fieldset")
        ?.disabled,
    ).toBe(false),
  );
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "Next test" },
  });
  const send = screen.getByRole<HTMLButtonElement>("button", {
    name: "Send message",
  });
  await waitFor(() => expect(send.disabled).toBe(false));
  fireEvent.click(send);
  await waitFor(() =>
    expect(screen.getByTestId("location").textContent).toContain("/runs/next"),
  );
  expect(posts).toHaveLength(1);
  expect(posts[0]?.path).toBe("/api/v1/threads/thread/inbox");
  expect(posts[0]?.body).toEqual({
    kind: "message",
    delivery: "next_run",
    input: { content: [{ type: "text", text: "Next test" }] },
    agent_id: "agent",
  });
});
it("keeps staged next-run options through active guidance and sends them after completion", async () => {
  const options = { overrides: { model: "text" } };
  const posts = mount({
    status: "running",
    runOverrides: { options },
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(
    screen.getByRole("switch", { name: "Override instructions" }),
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "Instructions override" }),
    {
      target: { value: "Answer briefly." },
    },
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "Use the smaller scope" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add guidance" }));
  await screen.findByText("Guidance applied.");
  expect(posts.map((p) => p.path)).toEqual(["/api/v1/threads/thread/inbox"]);
  // The dock reads its own entry, never the whole inbox history.
  expect(posts.reads).toContain("/api/v1/threads/thread/inbox/inb_new");
  expect(posts[0]?.body).toMatchObject({
    delivery: "steer",
    agent_id: "agent",
  });
  expect(posts[0]?.body).not.toHaveProperty("options");

  posts.finishRun();
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "Summarize the results" },
  });
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1].body).toMatchObject({
    delivery: "next_run",
    options: { overrides: { instructions: "Answer briefly." } },
  });
});
it("retains rejected guidance and never falls through to a new Run", async () => {
  const posts = mount({ status: "running", reject: true });
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "Keep this input" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add guidance" }));
  await screen.findByRole("alert");
  expect(
    screen
      .getByRole("textbox", { name: "Message" })
      .getAttribute("placeholder"),
  ).toBe("Add guidance while it works");
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveProperty(
    "value",
    "Keep this input",
  );
  fireEvent.click(screen.getByRole("button", { name: "Add guidance" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[1]).toEqual(posts[0]);
});
it.each(["waiting", "running"] as const)(
  "keeps a %s child Thread inspectable without mutation controls",
  async (status) => {
    mount({ origin: "child", status });
    await screen.findByText(
      "This thread is driven by the run that delegated to it. Continue the work from the parent thread.",
    );
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry run" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Continue without feedback" }),
    ).toBeNull();
    if (status === "waiting")
      await screen.findByText("Waiting for the application");
    if (status === "running")
      expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    fireEvent.click(
      await screen.findByRole("button", { name: /Queued messages/ }),
    );
    await screen.findByText("Queued test");
    for (const name of [
      "Queued message actions",
      "Move message up",
      "Move message down",
    ])
      expect(screen.queryByRole("button", { name })).toBeNull();
  },
);
it("shows feedback instead of a general composer while waiting", async () => {
  mount({ status: "waiting" });
  await screen.findByText("Waiting for your response");
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  expect(
    screen.getByRole("button", { name: "Continue without feedback" }),
  ).toBeTruthy();
});
it("does not offer input or retry on historical Runs", () => {
  mount({ status: "failed", historical: true });
  expect(
    screen.getByRole("link", { name: "Return to latest messages" }),
  ).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Retry run" })).toBeNull();
});
it("keeps guidance and stopping from a reader without run permission", () => {
  denied = ["run"];
  mount({ status: "running" });
  expect(
    screen.getByRole("textbox", { name: "Message" }).closest("fieldset")
      ?.disabled,
  ).toBe(true);
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
});

it("offers Stop in place of Send while a run is active and the draft is empty", async () => {
  const posts = mount({ status: "running" });
  expect(screen.queryByRole("button", { name: "Add guidance" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({
    path: "/api/v1/runs/run/cancel",
    body: null,
  });
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "Keep going, but smaller" },
  });
  expect(screen.getByRole("button", { name: "Add guidance" })).toBeTruthy();
});

it("resubmits a stopped text Run with its host policy even if the current model supports voice", async () => {
  const options = {
    max_usage: { requests: 3 },
    configuration: { allowed_hosts: ["example.com"] },
  };
  const posts = mount({
    status: "failed",
    realtime: true,
    resubmit: {
      input: {
        content: [
          { type: "text", text: "Run the checks" },
          { type: "url", url: "https://example.com/report" },
        ],
      },
      agent_revision_id: "rev_1",
      options,
    },
  });
  const message = await screen.findByRole("textbox", { name: "Message" });
  expect(message).toHaveProperty("value", "Run the checks");
  expect(screen.getByText("https://example.com/report")).toBeTruthy();
  await waitFor(() =>
    expect(message.closest("fieldset")?.disabled).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() =>
    expect(screen.getByTestId("location").textContent).toContain("/runs/next"),
  );
  expect(posts[0]?.body).toEqual({
    kind: "message",
    delivery: "next_run",
    input: {
      content: [
        { type: "text", text: "Run the checks" },
        { type: "url", url: "https://example.com/report" },
      ],
    },
    agent_id: "agent",
    agent_revision_id: "rev_1",
    options,
  });
});

it.each([false, true])(
  "resumes a waiting Run with default answers before sending the new message (question: %s)",
  async (question) => {
    const posts = mount({ status: "waiting", question });
    fireEvent.click(
      await screen.findByRole("button", { name: "Continue without feedback" }),
    );
    fireEvent.click(await screen.findByRole("switch"));
    fireEvent.change(await screen.findByRole("textbox", { name: "Message" }), {
      target: { value: "Try another way" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Resolve and continue" }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toContain(
        "/runs/resumed",
      ),
    );
    expect(posts.map(({ path, body }) => [path, body])).toEqual([
      [
        "/api/v1/runs/run/resume",
        question
          ? {
              approvals: {},
              calls: {
                call: { status: "failed", message: "No response was given" },
              },
            }
          : {
              approvals: {
                call: { action: "deny", reason: "No decision was given" },
              },
              calls: {},
            },
      ],
      [
        "/api/v1/threads/thread/inbox",
        {
          kind: "message",
          delivery: "steer",
          input: { content: [{ type: "text", text: "Try another way" }] },
          agent_id: "agent",
        },
      ],
    ]);
    expect(posts[0]?.key).toBe(`${posts[1]?.key}:resume`);
  },
);

it.each(["chat", "debug"])(
  "keeps %s selected when returning to the latest messages",
  async (view) => {
    mount({ historical: true, search: `?view=${view}` });
    expect(
      screen
        .getByRole("link", { name: "Return to latest messages" })
        .getAttribute("href"),
    ).toBe(
      `/workspace/design/sessions/session/threads/thread/runs/later?view=${view}&follow=latest`,
    );
  },
);

it("keeps retry identity until the message or execution policy changes", async () => {
  const posts = mount({ loseAcknowledgement: true });
  const user = userEvent.setup();
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "Retry this message" },
  });
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await screen.findByRole("alert");
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(posts[0].key).toBeTruthy();
  expect(posts[1]).toEqual(posts[0]);

  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Execution policy" }));
  const wait = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Wait before backgrounding",
  });
  fireEvent.input(wait, { target: { value: "2" } });
  fireEvent.input(wait, { target: { value: "-10000000000000000" } });
  await user.click(screen.getByRole("button", { name: "Execution policy" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.getByRole("button", { name: "Apply" })).toBeTruthy();
  expect(wait.checkValidity()).toBe(false);
  fireEvent.input(wait, { target: { value: "2" } });
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(posts).toHaveLength(3));
  expect(posts[2].key).not.toBe(posts[1].key);
  expect(posts[2].body).toMatchObject({
    options: { execution: { tools: { foreground_wait_seconds: 2 } } },
  });
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(posts).toHaveLength(4));
  expect(posts[3]).toEqual(posts[2]);
});

it("sends execution overrides once with next_run and returns the next message to inheritance", async () => {
  const posts = mount();
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Run options" }));
  expect(
    screen.queryByRole("button", { name: "Conversation setup" }),
  ).toBeNull();
  await user.click(
    screen.getByRole("switch", { name: "Override instructions" }),
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "Instructions override" }),
    { target: { value: "Answer briefly." } },
  );
  await user.click(screen.getByRole("button", { name: "Advanced overrides" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Overrides (JSON)" }), {
    target: { value: '{"model_settings":{"thinking":"high"},"skills":[]}' },
  });
  await user.click(screen.getByRole("button", { name: "Execution policy" }));
  screen.getByRole("combobox", { name: "Long-running tools" }).focus();
  await user.keyboard("[ArrowDown]");
  await user.click(
    await screen.findByRole("option", { name: "Inline — wait for tools" }),
  );
  await user.click(
    screen.getByRole("combobox", { name: "When new messages arrive" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "At the next boundary" }),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Message" }), {
    target: { value: "One run" },
  });
  await user.click(screen.getByRole("button", { name: "Send message" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({
    delivery: "next_run",
    options: {
      execution: { tools: { mode: "inline" }, steering: "boundary" },
      overrides: {
        instructions: "Answer briefly.",
        model_settings: { thinking: "high" },
        skills: [],
      },
    },
  });
  await user.click(screen.getByRole("button", { name: "Run options" }));
  await user.click(screen.getByRole("button", { name: "Execution policy" }));
  expect(
    screen
      .getByRole("switch", { name: "Override instructions" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  expect(screen.queryByRole("img", { name: "Settings modified" })).toBeNull();
  expect(
    screen.getByRole("combobox", { name: "Long-running tools" }).textContent,
  ).toBe("Use thread settings");
  expect(
    screen.getByRole("combobox", { name: "When new messages arrive" })
      .textContent,
  ).toBe("Use thread settings");
});

function TestDock(props: ComponentProps<typeof RunDock>) {
  return (
    <ThreadDock thread={props.thread}>
      <RunDock {...props} />
    </ThreadDock>
  );
}

it.each(["waiting", "running"] as const)(
  "keeps external %s sessions observable without execution controls",
  async (status) => {
    const posts = mount({ status, consoleStarted: false });
    fireEvent.click(
      await screen.findByRole("button", { name: /Queued messages/ }),
    );
    await screen.findByText("Queued test");
    if (status === "waiting")
      await screen.findByText("Waiting for the application");
    for (const name of [
      "Stop",
      "Resubmit",
      "Continue without feedback",
      "Get control",
      "Take control",
      "Run options",
      "Queued message actions",
      "Create branch",
    ])
      expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
    expect(posts).toHaveLength(0);
  },
);

it.each([
  { status: "completed", historical: true, visible: false },
  { status: "waiting", historical: false, visible: false },
  { status: "completed", historical: false, visible: true },
] as const)(
  "gates the voice composer for $status and historical=$historical",
  async ({ status, historical, visible }) => {
    mount({ status, historical, realtime: true });
    if (visible)
      await screen.findByRole("button", { name: "Start voice chat" });
    expect(
      Boolean(screen.queryByRole("button", { name: "Start voice chat" })),
    ).toBe(visible);
  },
);

it("blocks HTTP submit without disabling the Run draft during the availability check", async () => {
  let resolve!: () => void;
  const realtimePending = new Promise<void>((done) => {
    resolve = done;
  });
  const posts = mount({ realtime: true, realtimePending });
  const editor = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "Message",
  });
  expect(editor.disabled).toBe(false);
  fireEvent.change(editor, { target: { value: "Continue aloud" } });
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Send message" })
      .disabled,
  ).toBe(true);
  fireEvent.keyDown(editor, { key: "Enter", ctrlKey: true });
  expect(posts).toHaveLength(0);
  resolve();
  await screen.findByRole("button", { name: "Start voice chat" });
  expect(editor.value).toBe("Continue aloud");
});

it("keeps the dialing call mounted when the Thread announces its successor first", async () => {
  let resume!: () => void;
  const contextReady = new Promise<void>((resolve) => {
    resume = resolve;
  });
  const close = vi.fn();
  vi.stubGlobal(
    "AudioContext",
    class {
      resume = () => contextReady;
      close = close;
    },
  );
  try {
    const dock = mount({ realtime: true });
    fireEvent.click(
      await screen.findByRole("button", { name: "Start voice chat" }),
    );
    dock.changeThread({ current_run_id: "next" });
    const stop = screen.getByRole("button", { name: "End call" });
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(stop);
    expect(close).toHaveBeenCalledOnce();
  } finally {
    resume();
    vi.unstubAllGlobals();
  }
});

it("can stop a realtime Run owned by another client without offering socket input", async () => {
  const requests = mount({
    status: "running",
    realtime: true,
    runOverrides: { trigger: "realtime" },
  });
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  await waitFor(() =>
    expect(requests[0]?.path).toBe("/api/v1/runs/run/cancel"),
  );
});
