import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./workspace-composer-panel";
import "../../i18n";
import { Link, MemoryRouter, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ToastProvider, TooltipProvider } from "a13n-ui";
import { ComposerPanelContext } from "./panel-context";
import { WorkspaceComposer, ComposerShortcut } from "./workspace-composer";

const scope = vi.hoisted(() => ({ user: "usr_test", workspace: "ws_test" }));
const api = vi.hoisted(() => ({ POST: vi.fn(), GET: vi.fn() }));
vi.mock("../../auth/context", () => ({
  useAuth: () => ({ data: { user: { value: { id: scope.user } } } }),
  useClient: () => ({ http: api, workspace: () => api }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: scope.workspace },
    basePath: `/workspace/${scope.workspace}`,
    can: () => true,
  }),
}));
vi.mock("../conversations/session-stream", () => ({
  SessionStreamProvider: () => null,
}));
afterEach(() => {
  cleanup();
  localStorage.clear();
  scope.user = "usr_test";
  scope.workspace = "ws_test";
});

function Location() {
  return <output>{useLocation().pathname}</output>;
}

function renderWorkspace() {
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <ToastProvider closeLabel="Dismiss">
        <MemoryRouter initialEntries={["/workspace/ws_test/schedules"]}>
          <WorkspaceComposer>
            <ComposerShortcut />
            <Link to="/workspace/ws_test/schedules/sch_test/">
              View schedule
            </Link>
            <Location />
          </WorkspaceComposer>
        </MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

it("names the icon-only shortcut, opens its tooltip to the right, and blocks activation while pending", async () => {
  const user = userEvent.setup();
  const show = vi.fn();
  const panel = {
    available: true,
    pending: false,
    open: false,
    show,
    launch: vi.fn(),
    setPageReference: vi.fn(),
    setFullPage: vi.fn(),
  };
  const shortcut = (pending: boolean) => (
    <TooltipProvider>
      <ComposerPanelContext.Provider value={{ ...panel, pending }}>
        <ComposerShortcut compact />
      </ComposerPanelContext.Provider>
    </TooltipProvider>
  );
  const { rerender } = render(shortcut(false));
  const button = screen.getByRole("button", { name: "Ask Composer" });
  expect(button.textContent).toBe("");
  await user.tab();
  expect(document.activeElement).toBe(button);
  const tooltip = await screen.findByText("Ask Composer");
  expect(tooltip.getAttribute("data-side")).toBe("right");
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByText("Ask Composer")).toBeNull());
  await user.keyboard("{Enter}");
  expect(show).toHaveBeenCalledTimes(1);

  rerender(shortcut(true));
  expect(screen.getByRole("button", { name: "Ask Composer", busy: true })).toBe(
    button,
  );
  expect(button).toHaveProperty("disabled", true);
  await user.click(button);
  expect(show).toHaveBeenCalledTimes(1);
});

function mockComposerChoices(thread?: object, run?: object) {
  api.GET.mockImplementation(async (path: string) => ({
    response: new Response(null),
    data:
      path.includes("model-providers") || path.endsWith("/providers")
        ? { items: [{ id: "mp", enabled: true }] }
        : path.endsWith("/models")
          ? {
              items: [
                {
                  key: "model-test",
                  name: "Test model",
                  provider_id: "mp",
                  enabled: true,
                  config: { model_name: "test" },
                },
              ],
            }
          : path.includes("/runs/")
            ? run
            : path.includes("/threads/")
              ? thread
              : { items: [] },
  }));
}

it("remembers applied options across new sessions until defaults are applied", async () => {
  const user = userEvent.setup();
  mockComposerChoices();
  api.POST.mockResolvedValue({ data: { id: "ap_composer" } });
  async function openPanel() {
    renderWorkspace();
    await user.click(screen.getByRole("button", { name: "Ask Composer" }));
    const panel = within(
      await screen.findByRole("complementary", { name: "Agent Composer" }),
    );
    await panel.findByRole("button", { name: "Run options" });
    return panel;
  }
  const legacyKey = "a13n-composer-options:v1:usr_test:ws_test:ap_composer";
  localStorage.setItem(
    legacyKey,
    JSON.stringify({ options: { overrides: { instructions: "Old draft" } } }),
  );
  let panel = await openPanel();
  expect(localStorage.getItem(legacyKey)).toBeNull();
  async function newSession() {
    const input = panel.getByRole("textbox", { name: "Message" });
    await user.click(panel.getByRole("button", { name: "New session" }));
    await waitFor(() => expect(input.isConnected).toBe(false));
  }
  const edit = async () =>
    user.click(await panel.findByRole("button", { name: "Run options" }));
  const click = (name: string) =>
    user.click(screen.getByRole("button", { name }));
  await edit();
  await user.click(await screen.findByRole("combobox", { name: "Model" }));
  await user.click(await screen.findByRole("option", { name: /Test model/ }));
  await user.click(
    screen.getByRole("switch", { name: "Override instructions" }),
  );
  await user.type(
    screen.getByRole("textbox", { name: "Instructions override" }),
    "Use examples.",
  );
  await click("Advanced overrides");
  fireEvent.change(screen.getByRole("textbox", { name: "Overrides (JSON)" }), {
    target: {
      value:
        '{"model_settings":{"thinking":false,"temperature":0.2},"skills":[]}',
    },
  });
  await click("Apply");
  await newSession();
  expect(
    await panel.findByRole("button", { name: "Model: Test model" }),
  ).toBeTruthy();
  await click("Thinking effort: Off");
  expect(
    screen
      .getByRole("switch", { name: "Override instructions" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  await click("Advanced overrides");
  const json = screen.getByRole("textbox", {
    name: "Overrides (JSON)",
  }) as HTMLTextAreaElement;
  expect(JSON.parse(json.value)).toEqual({
    model_settings: { thinking: false },
  });
  await click("Restore defaults");
  await click("Cancel");

  // Remount the workspace with the same browser storage.
  for (const [userId, workspaceId] of [
    ["usr_other", "ws_test"],
    ["usr_test", "ws_other"],
  ] as const) {
    cleanup();
    scope.user = userId;
    scope.workspace = workspaceId;
    const other = await openPanel();
    expect(other.queryByRole("img", { name: "Settings modified" })).toBeNull();
  }
  cleanup();
  scope.user = "usr_test";
  scope.workspace = "ws_test";
  panel = await openPanel();
  expect(panel.getByRole("img", { name: "Settings modified" })).toBeTruthy();
  await edit();
  await click("Restore defaults");
  await click("Apply");
  await newSession();
  expect(panel.queryByRole("img", { name: "Settings modified" })).toBeNull();
});

it("keeps drafts and retries the first submission in place, then continues and expands the same thread", async () => {
  const user = userEvent.setup();
  const message = "Run status?";
  const instructions = "Be brief.";
  const thread = {
    id: "thread_1",
    session_id: "sess_1",
    last_run_id: "run_1",
    current_run_id: null,
  };
  const run = {
    id: "run_1",
    thread_id: thread.id,
    session_id: thread.session_id,
    status: "completed",
  };
  mockComposerChoices(thread, run);
  let first = true;
  api.POST.mockImplementation(async (path: string) => {
    if (path.endsWith("agent-composer")) return { data: { id: "ap_composer" } };
    if (path.endsWith("/uploads"))
      return { data: { upload_id: "upload_1", filename: "schedule.png" } };
    if (path.endsWith("/assets"))
      return { data: { id: "asset_1", name: "schedule.png" } };
    if (first) {
      first = false;
      throw new Error("Connection lost");
    }
    return { data: { thread, run } };
  });
  renderWorkspace();
  const open = screen.getByRole("button", {
    name: "Ask Composer",
    expanded: false,
  });
  expect(within(open).getByText("Ask Composer")).toBeTruthy();
  expect(open.hasAttribute("title")).toBe(false);
  await user.click(open);
  const panel = within(
    await screen.findByRole("complementary", { name: "Agent Composer" }),
  );
  expect(
    screen.getByRole("button", { name: "Ask Composer", expanded: true }),
  ).toBe(open);
  expect(open.getAttribute("data-open")).toBe("true");
  const input = await panel.findByRole("textbox", { name: "Message" });
  expect(
    api.POST.mock.calls.filter(([path]) => path.endsWith("/threads")),
  ).toHaveLength(0);
  expect(
    panel.getByRole("button", { name: "Preview Schedules" }),
  ).toBeDefined();
  await user.click(screen.getByRole("link", { name: "View schedule" }));
  await user.click(
    panel.getByRole("button", { name: "Reference current page" }),
  );
  const chip = panel.getByRole("button", {
    name: "Preview Schedules · sch_test",
  });
  await user.click(chip);
  const preview = await screen.findByRole("dialog", {
    name: "Reference sent with your message",
  });
  const reference = JSON.parse(preview.querySelector("pre")!.textContent!);
  expect(reference).toEqual({
    label: "Schedules · sch_test",
    value: {
      page: "/workspace/ws_test/schedules/sch_test/",
      workspace_id: "ws_test",
      schedule_id: "sch_test",
    },
  });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(preview.isConnected).toBe(false));
  const runOptions = panel.getByRole("button", { name: "Run options" });
  await user.click(runOptions);
  await user.click(await screen.findByRole("combobox", { name: "Model" }));
  await user.click(await screen.findByRole("option", { name: /Test model/ }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.type(input, message);
  const image = new File(["screenshot"], "schedule.png", { type: "image/png" });
  const nativePaste = fireEvent.paste(input, {
    clipboardData: {
      files: [],
      getData: () => "Accompanying text",
      items: [{ kind: "file", type: image.type, getAsFile: () => image }],
    },
  });
  expect(nativePaste).toBe(true);
  await panel.findByText("schedule.png");
  await user.click(panel.getByRole("button", { name: "Close" }));
  await user.click(open);
  expect((input as HTMLTextAreaElement).value).toBe(message);
  const send = panel.getByRole("button", { name: "Send" });
  await user.click(send);
  await panel.findByText("Connection lost", { exact: false });
  await user.click(send);
  await waitFor(() => expect((input as HTMLTextAreaElement).value).toBe(""));
  const starts = api.POST.mock.calls.filter(([path]) =>
    path.endsWith("/threads"),
  );
  expect(starts).toHaveLength(2);
  expect(starts[0]).toEqual(starts[1]);
  expect(starts[0]![1].body.options).toEqual({
    overrides: { model: "model-test" },
  });
  expect(starts[0]![1].body.input.content[0].text).toBe(
    `${message}\n\nConsole reference: ${JSON.stringify(reference)}`,
  );
  expect(starts[0]![1].body.input.content[1]).toEqual({
    type: "asset",
    asset_id: "asset_1",
  });
  await user.click(panel.getByRole("button", { name: "Remove reference" }));
  expect(panel.getByRole("img", { name: "Settings modified" })).toBeTruthy();
  await user.click(panel.getByRole("button", { name: "Run options" }));
  await user.click(
    screen.getByRole("switch", { name: "Override instructions" }),
  );
  await user.type(
    screen.getByRole("textbox", { name: "Instructions override" }),
    instructions,
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.type(input, "Continue");
  await user.click(send);
  await waitFor(() =>
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/threads/{thread_id}/inbox",
      expect.objectContaining({
        params: expect.objectContaining({ path: { thread_id: thread.id } }),
        body: {
          agent_id: "ap_composer",
          delivery: "next_run",
          options: { overrides: { model: "model-test", instructions } },
          input: { content: [{ type: "text", text: "Continue" }] },
        },
      }),
    ),
  );
  await waitFor(() => expect(input).toHaveProperty("value", ""));
  await user.click(
    await panel.findByRole("button", { name: "Model: Test model" }),
  );
  expect(
    screen
      .getByRole("switch", { name: "Override instructions" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(panel.getByRole("button", { name: "Open conversation" }));
  await screen.findByText(
    /\/sessions\/sess_1\/threads\/thread_1\/runs\/run_1/,
    {
      selector: "output",
    },
  );
}, 15_000);

it("submits questions, approvals and private card results together and follows the resumed thread in place", async () => {
  const user = userEvent.setup();
  const call = {
    tool_name: "ask_user_question",
    tool_call_id: "call_time",
    arguments: {
      questions: [
        {
          header: "Time zone",
          question: "Which time zone?",
          options: [
            { label: "Shanghai", description: "Use local time" },
            { label: "UTC", description: "Use UTC" },
          ],
        },
      ],
    },
  };
  const waiting = {
    id: "run_wait",
    thread_id: "thread_1",
    session_id: "sess_1",
    status: "waiting",
    pending: {
      calls: [
        call,
        {
          tool_name: "configure_egress_credential",
          tool_call_id: "private",
          arguments: {
            request: {
              action: "create",
              name: "Example",
              allowed_hosts: ["example.com"],
            },
          },
        },
      ],
      approvals: [{ tool_name: "create_schedule", tool_call_id: "approve" }],
    },
  };
  const next = {
    ...waiting,
    id: "run_next",
    status: "completed",
    pending: null,
  };
  let thread = {
    id: waiting.thread_id,
    session_id: waiting.session_id,
    last_run_id: waiting.id,
    current_run_id: null,
  };
  api.GET.mockImplementation(async (path, { params }) => ({
    data:
      path.endsWith("/providers") || path.includes("model-providers")
        ? { items: [{ id: "mp", enabled: true }] }
        : path.endsWith("/models")
          ? { items: [{ provider_id: "mp", enabled: true }] }
          : path.includes("/runs/")
            ? params.path.run_id === next.id
              ? next
              : waiting
            : thread,
  }));
  api.POST.mockImplementation(async (path) => {
    if (path.endsWith("agent-composer")) return { data: { id: "ap_composer" } };
    if (path.endsWith("/resume")) {
      thread = { ...thread, last_run_id: next.id };
      return { data: next };
    }
    return { data: { thread, run: waiting } };
  });

  renderWorkspace();
  const open = screen.getByRole("button", { name: "Ask Composer" });
  await user.click(open);
  const panel = within(
    await screen.findByRole("complementary", { name: "Agent Composer" }),
  );
  await user.type(
    await panel.findByRole("textbox", { name: "Message" }),
    "Create a schedule",
  );
  await user.click(panel.getByRole("button", { name: "Send" }));
  const answer = await panel.findByRole("button", { name: "Submit responses" });
  expect((answer as HTMLButtonElement).disabled).toBe(true);
  expect(panel.queryByRole("textbox", { name: "Message" })).toBeNull();
  await user.click(panel.getByRole("radio", { name: /Shanghai/ }));
  await user.click(panel.getByRole("button", { name: "Close" }));
  await user.click(open);
  expect(panel.getByRole("radio", { name: /Shanghai/ })).toHaveProperty(
    "checked",
    true,
  );
  await user.click(panel.getByRole("button", { name: "Approve once" }));
  expect(answer).toHaveProperty("disabled", true);
  await user.click(panel.getByRole("button", { name: "Cancel configuration" }));
  await user.click(panel.getByRole("button", { name: "Submit responses" }));
  await waitFor(() =>
    expect(api.POST).toHaveBeenCalledWith(
      "/api/v1/runs/{run_id}/resume",
      expect.objectContaining({
        params: expect.objectContaining({ path: { run_id: waiting.id } }),
        body: {
          calls: {
            private: { status: "returned", value: { status: "cancelled" } },
            call_time: {
              status: "returned",
              value: { answers: { "Which time zone?": "Shanghai" } },
            },
          },
          approvals: { approve: { action: "approve" } },
        },
      }),
    ),
  );
  await panel.findByRole("textbox", { name: "Message" });
  expect(panel.queryByRole("button", { name: "Submit responses" })).toBeNull();
  expect(screen.getByRole("status").textContent).toBe(
    "/workspace/ws_test/schedules",
  );
  await user.click(panel.getByRole("button", { name: "Open conversation" }));
  expect(screen.getByRole("status").textContent).toContain(
    "/threads/thread_1/runs/run_next",
  );
});
