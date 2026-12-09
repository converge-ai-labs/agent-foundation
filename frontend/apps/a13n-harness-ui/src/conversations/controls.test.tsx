// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { ThreadSelections } from "./configuration";
import { DecisionForm } from "./decisions";
import { Child } from "./details";

afterEach(cleanup);
function harness(client: object) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queries}>
        <TransportContext value={{ client } as Transport}>
          <MemoryRouter>{children}</MemoryRouter>
        </TransportContext>
      </QueryClientProvider>
    );
  };
}
const configuration: Schema<"ResolvedThreadConfiguration"> = {
  version: 1,
  agent_source: { kind: "agent", id: "agent-one" },
  environment_profile_id: "local",
};
it("keeps dirty selections on external changes and requires review before versioned apply", async () => {
  const PATCH = vi.fn().mockResolvedValue({
    data: {
      thread_id: "one",
      metadata_version: 1,
      configuration: { ...configuration, version: 3 },
    },
  });
  const wrapper = harness({
    PATCH,
    GET: vi.fn(async (path) => ({
      data:
        path === "/api/projects"
          ? []
          : {
              agents: [],
              environments: [],
              mcp_servers: [{ resource_id: "mcp-one", name: "Tools" }],
            },
    })),
  });
  const view = render(
    <ThreadSelections threadId="one" configuration={configuration} />,
    { wrapper },
  );
  fireEvent.click(screen.getByText("Change settings for the next run"));
  const checkbox = await screen.findByRole("checkbox", { name: "Tools" });
  fireEvent.click(checkbox);
  view.rerender(
    <ThreadSelections
      threadId="one"
      configuration={{
        ...configuration,
        version: 2,
        agent_source: { kind: "agent", id: "other-agent" },
      }}
    />,
  );
  expect(checkbox.getAttribute("aria-checked")).toBe("true");
  expect(
    (
      screen.getByRole("button", {
        name: "Save for next run",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(screen.getByText(/Your edits are based on version 1/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Keep my edits" }));
  fireEvent.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() => expect(PATCH).toHaveBeenCalledOnce());
  expect(PATCH.mock.calls[0][1].body).toEqual({
    expected_version: 2,
    patch: { mcp_server_ids: ["mcp-one"] },
  });
});
it("clears a saved default Model with an explicit null versioned patch", async () => {
  const user = userEvent.setup();
  const PATCH = vi.fn().mockResolvedValue({
    data: {
      thread_id: "one",
      metadata_version: 1,
      configuration: { ...configuration, version: 2, default_model_id: null },
    },
  });
  const wrapper = harness({
    PATCH,
    GET: vi.fn(async (path) => ({
      data:
        path === "/api/projects"
          ? []
          : {
              agents: [],
              environments: [],
              models: [
                {
                  model_id: "model-one",
                  name: "Saved model",
                  route: "custom:one",
                },
              ],
            },
    })),
  });
  render(
    <ThreadSelections
      threadId="one"
      configuration={{ ...configuration, default_model_id: "model-one" }}
    />,
    { wrapper },
  );
  fireEvent.click(screen.getByText("Change settings for the next run"));
  const choice = await screen.findByRole("combobox", { name: "Default model" });
  await waitFor(() => expect(choice.textContent).toBe("Saved model"));
  await user.click(choice);
  await user.click(
    await screen.findByRole("option", { name: "Follow Agent model" }),
  );
  await user.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() => expect(PATCH).toHaveBeenCalledOnce());
  expect(PATCH.mock.calls[0][1].body).toEqual({
    expected_version: 1,
    patch: { default_model_id: null },
  });
  // The parent inspection still holds version 1; the acknowledgement owns the
  // visible value and the next write's version without another GET.
  await waitFor(() => expect(choice.textContent).toBe("Follow Agent model"));
  await user.click(choice);
  await user.click(await screen.findByRole("option", { name: "Saved model" }));
  await user.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() => expect(PATCH).toHaveBeenCalledTimes(2));
  expect(PATCH.mock.calls[1][1].body).toEqual({
    expected_version: 2,
    patch: { default_model_id: "model-one" },
  });
});

it("keeps embedded selection actions in the dialog footer and removes them after saving", async () => {
  const footer = document.createElement("div");
  document.body.append(footer);
  const PATCH = vi.fn().mockResolvedValue({
    data: {
      thread_id: "one",
      metadata_version: 1,
      configuration: {
        ...configuration,
        version: 2,
        mcp_server_ids: ["mcp-one"],
      },
    },
  });
  const wrapper = harness({
    PATCH,
    GET: vi.fn(async (path) => ({
      data:
        path === "/api/projects"
          ? []
          : {
              agents: [],
              environments: [],
              mcp_servers: [{ resource_id: "mcp-one", name: "Tools" }],
            },
    })),
  });
  const view = render(
    <ThreadSelections
      threadId="one"
      configuration={configuration}
      embedded
      actionsContainer={footer}
    />,
    { wrapper },
  );
  try {
    const checkbox = await screen.findByRole("checkbox", { name: "Tools" });
    expect(
      screen.queryByRole("button", { name: "Save for next run" }),
    ).toBeNull();
    fireEvent.click(checkbox);
    expect(
      footer.contains(
        screen.getByRole("button", { name: "Save for next run" }),
      ),
    ).toBe(true);
    fireEvent.click(
      screen.getByRole("button", { name: "Discard selection edits" }),
    );
    expect(
      screen.queryByRole("button", { name: "Save for next run" }),
    ).toBeNull();
    expect(checkbox.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole("button", { name: "Save for next run" }));
    await waitFor(() => expect(PATCH).toHaveBeenCalledOnce());
    expect(PATCH.mock.calls[0][1].body).toEqual({
      expected_version: 1,
      patch: { mcp_server_ids: ["mcp-one"] },
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Save for next run" }),
      ).toBeNull(),
    );
    view.unmount();
    expect(footer.childElementCount).toBe(0);
  } finally {
    view.unmount();
    footer.remove();
  }
});

const batch = {
  thread_id: "one",
  continuation_id: "C1",
  requests: [
    {
      kind: "question",
      tool_name: "ask",
      request_id: "question-one",
      questions: [
        {
          question: "Which direction?",
          header: "Direction",
          multi_select: false,
          options: [
            { label: "Left", description: "Choose left" },
            { label: "Right", description: "Choose right" },
          ],
        },
      ],
    },
  ],
} as Schema<"DecisionBatchView">;
it("sends a complete decision set keyed by question text and does not retry an unknown acknowledgement", async () => {
  const POST = vi.fn().mockRejectedValue(new TypeError("Connection lost"));
  render(<DecisionForm threadId="one" batch={batch} reconcile={vi.fn()} />, {
    wrapper: harness({ POST }),
  });
  expect(
    (
      screen.getByRole("button", {
        name: "Submit responses",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(false);
  fireEvent.click(screen.getByRole("radio", { name: "Left Choose left" }));
  fireEvent.click(screen.getByRole("button", { name: "Submit responses" }));
  await screen.findByText(/confirm delivery/);
  expect(POST.mock.calls[0][1].body).toEqual({
    expected_continuation_id: "C1",
    responses: [
      {
        kind: "question",
        request_id: "question-one",
        answers: { "Which direction?": "Left" },
      },
    ],
  });
  fireEvent.click(screen.getByRole("button", { name: "Submit responses" }));
  expect(POST).toHaveBeenCalledOnce();
});
it("invalidating a previously complete answer prevents stale submission", () => {
  const POST = vi.fn();
  render(<DecisionForm threadId="one" batch={batch} reconcile={vi.fn()} />, {
    wrapper: harness({ POST }),
  });
  fireEvent.click(screen.getByRole("radio", { name: "Left Choose left" }));
  fireEvent.change(
    screen.getByRole("textbox", { name: "Or write your own answer" }),
    { target: { value: "other" } },
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "Or write your own answer" }),
    { target: { value: "" } },
  );
  fireEvent.click(screen.getByRole("button", { name: "Submit responses" }));
  expect(POST).not.toHaveBeenCalled();
});
it("keeps uncertain child Stop disabled and addresses the exact parent execution", async () => {
  const POST = vi
    .fn()
    .mockRejectedValue(new ApiError("Proxy unavailable", 502));
  const child = {
    execution_id: "child-one",
    root_thread_id: "root",
    parent_thread_id: "parent",
    subagent_name: "Explorer",
    persisted_status: "running",
    local_status: "active",
    segment_index: 0,
    child_thread_id: "child-thread",
    child_run_id: "child-run",
    composition_id: "composition",
    child_definition_id: "explorer",
    resumable: false,
    created_at: "2026-09-12T00:00:00Z",
    updated_at: "2026-09-12T00:00:00Z",
    activity: {},
    available_actions: ["steer", "cancel"],
  } as Schema<"ChildExecutionView">;
  render(<Child child={child} reconcile={vi.fn()} />, {
    wrapper: harness({
      POST,
      GET: vi.fn().mockResolvedValue({ data: { outputs: [] } }),
    }),
  });
  fireEvent.click(screen.getByText("Explorer - running"));
  expect(screen.queryByRole("textbox")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Stop subagent" }));
  await screen.findByText(/confirm delivery/);
  expect(POST.mock.calls[0]).toEqual([
    "/api/threads/{thread_id}/children/{execution_id}/cancel",
    { params: { path: { thread_id: "parent", execution_id: "child-one" } } },
  ]);
  fireEvent.click(await screen.findByRole("button", { name: "Stop subagent" }));
  expect(POST).toHaveBeenCalledOnce();
});

it("disables selection editing during the submitted versioned write", async () => {
  const PATCH = vi.fn(() => new Promise(() => {}));
  const wrapper = harness({
    PATCH,
    GET: vi.fn(async (path) => ({
      data:
        path === "/api/projects"
          ? []
          : {
              agents: [],
              environments: [],
              mcp_servers: [
                { resource_id: "a", name: "A" },
                { resource_id: "b", name: "B" },
              ],
            },
    })),
  });
  render(<ThreadSelections threadId="one" configuration={configuration} />, {
    wrapper,
  });
  fireEvent.click(screen.getByText("Change settings for the next run"));
  fireEvent.click(await screen.findByRole("checkbox", { name: "A" }));
  fireEvent.click(screen.getByRole("button", { name: "Save for next run" }));
  await waitFor(() => expect(PATCH).toHaveBeenCalledOnce());
  const blockedChoice = screen.getByRole("checkbox", { name: "B" });
  expect(blockedChoice.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(blockedChoice);
  expect(blockedChoice.getAttribute("aria-checked")).toBe("false");
  expect(
    screen.getByRole("combobox", { name: "Agent" }).matches(":disabled"),
  ).toBe(true);
});
it("submits an external denial with a valid default reason, and no invented result", async () => {
  const POST = vi
    .fn()
    .mockResolvedValue({ data: { receipt_id: "receipt-one" } });
  render(
    <DecisionForm
      threadId="one"
      reconcile={vi.fn()}
      batch={{
        continuation_id: "C1",
        requests: [
          {
            kind: "external",
            request_id: "external-one",
            tool_name: "Review",
            arguments: {},
          },
        ],
      }}
    />,
    { wrapper: harness({ POST }) },
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "External result" }));
  await user.click(await screen.findByRole("option", { name: "Deny" }));
  fireEvent.click(screen.getByRole("button", { name: "Submit responses" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  expect(POST.mock.calls[0][1].body.responses).toEqual([
    {
      kind: "external",
      request_id: "external-one",
      denied: true,
      denial_message: "Denied.",
    },
  ]);
});
it("validates an approval override as a JSON object before allowing the complete response", async () => {
  const POST = vi
    .fn()
    .mockResolvedValue({ data: { receipt_id: "receipt-one" } });
  render(
    <DecisionForm
      threadId="one"
      reconcile={vi.fn()}
      batch={{
        continuation_id: "C1",
        requests: [
          {
            kind: "approval",
            request_id: "approval-one",
            tool_name: "Run",
            arguments: { command: "inspect" },
            override_allowed: true,
          },
        ],
      }}
    />,
    { wrapper: harness({ POST }) },
  );
  fireEvent.click(screen.getByRole("button", { name: "Edit arguments" }));
  const input = screen.getByRole("textbox", {
    name: "Replacement arguments (JSON object)",
  });
  fireEvent.change(input, { target: { value: "[]" } });
  expect(
    (
      screen.getByRole("button", {
        name: "Approve edits",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  fireEvent.change(input, { target: { value: '{"command":"review"}' } });
  fireEvent.click(screen.getByRole("button", { name: "Approve edits" }));
  await waitFor(() => expect(POST).toHaveBeenCalledOnce());
  expect(POST.mock.calls[0][1].body.responses).toEqual([
    {
      kind: "approval",
      request_id: "approval-one",
      approved: true,
      override_arguments: { command: "review" },
    },
  ]);
});

it("shows the server deadline despite clock skew and refetches at expiry without submitting drafts", () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
  const POST = vi.fn();
  const reconcile = vi.fn();
  const timedBatch = {
    ...batch,
    server_time: "2020-01-01T00:00:00Z",
    expires_at: "2020-01-01T00:00:02Z",
  };
  const view = render(
    <DecisionForm threadId="one" batch={timedBatch} reconcile={reconcile} />,
    { wrapper: harness({ POST }) },
  );
  try {
    expect(screen.getByText(/2 seconds left/)).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "Left Choose left" }));
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getByText(/1 second left/)).toBeTruthy();
    // A second participant/refetch sees the same deadline, not another full window.
    view.rerender(
      <DecisionForm
        threadId="one"
        batch={{ ...timedBatch, server_time: "2020-01-01T00:00:01Z" }}
        reconcile={reconcile}
      />,
    );
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getByText(/Waiting for the result/)).toBeTruthy();
    expect(
      (
        screen.getByRole("button", {
          name: "Submit responses",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(reconcile).toHaveBeenCalledOnce();
    expect(POST).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1000));
    expect(reconcile).toHaveBeenCalledOnce();
  } finally {
    view.unmount();
    vi.useRealTimers();
  }
});

it("unmounting a timed form never sends a response and a restored untimed batch stays answerable", () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
  const POST = vi.fn();
  const reconcile = vi.fn();
  const wrapper = harness({ POST });
  const view = render(
    <DecisionForm
      threadId="one"
      batch={{
        ...batch,
        server_time: "2020-01-01T00:00:00Z",
        expires_at: "2020-01-01T00:00:01Z",
      }}
      reconcile={reconcile}
    />,
    { wrapper },
  );
  view.unmount();
  try {
    act(() => vi.advanceTimersByTime(2000));
    expect(POST).not.toHaveBeenCalled();
    expect(reconcile).not.toHaveBeenCalled();
    const restored = render(
      <DecisionForm threadId="one" batch={batch} reconcile={reconcile} />,
      { wrapper },
    );
    expect(screen.queryByText(/seconds? left/)).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Left Choose left" }));
    expect(
      (
        screen.getByRole("button", {
          name: "Submit responses",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
    restored.unmount();
  } finally {
    vi.useRealTimers();
  }
});

it("writes the full reviewed directory bundle when editing New Chat roots", async () => {
  const { RunEnvironments } = await import("./thread-run-choices");
  const onChange = vi.fn();
  const wrapper = harness({ GET: vi.fn(async () => ({ data: [] })) });
  render(
    <RunEnvironments
      configuration={{
        ...configuration,
        working_directory_mode: "project",
        local_roots: ["/old"],
        environment_bindings: [
          {
            device_id: "device-build",
            alias: "build",
            working_directory: "/remote",
          },
        ],
        default_environment: "build",
      }}
      onChange={onChange}
      disabled={false}
    />,
    { wrapper },
  );
  const user = userEvent.setup();
  await user.click(
    screen.getByRole("button", {
      name: "Environments",
      description: "2 environments - 2 directories",
    }),
  );
  expect(
    screen.getByRole("button", { name: "Follow Project", pressed: true }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Edit directory 1" }));
  const path = screen.getByRole("textbox", { name: "Server directory" });
  await user.clear(path);
  await user.type(path, "/selected{Enter}");
  expect(
    screen.getByRole("button", { name: "Custom", pressed: true }),
  ).toBeTruthy();
  expect(onChange).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(onChange).toHaveBeenCalledWith({
    local_roots: ["/selected"],
    environment_bindings: [
      {
        device_id: "device-build",
        alias: "build",
        working_directory: "/remote",
      },
    ],
    default_environment: "build",
  });
});

it("recovers a missing inherited source directly from the saved Composer", async () => {
  const { SavedEnvironments } = await import("./thread-run-choices");
  const initial = {
    ...configuration,
    agent_source: { kind: "agent", id: "agent-one" },
    project_id: "missing-project",
    working_directory_mode: "project",
    working_directories_available: false,
    local_roots: ["/stale"],
  } satisfies Schema<"ThreadConfigurationView">;
  const save = vi.fn().mockResolvedValue(undefined);
  render(
    <SavedEnvironments
      configuration={initial}
      active={false}
      disabled={false}
      save={save}
      refresh={async () => initial}
    />,
    { wrapper: harness({ GET: vi.fn(async () => ({ data: [] })) }) },
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Environments" }));
  expect(screen.getByText("Working directories unavailable")).toBeTruthy();
  expect(screen.queryByTitle("/stale")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add folder" }));
  await user.type(
    screen.getByRole("textbox", { name: "Server directory" }),
    "/recovered{Enter}",
  );
  expect(
    screen.getByRole("button", { name: "Custom", pressed: true }),
  ).toBeTruthy();
  expect(screen.queryByText("Working directories unavailable")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(save).toHaveBeenCalledExactlyOnceWith(1, {
    working_directory_mode: "custom",
    local_roots: ["/recovered"],
    environment_bindings: [],
    default_environment: null,
  });
});

it("keeps the reviewed directory bundle after a Composer configuration conflict", async () => {
  const { SavedEnvironments } = await import("./thread-run-choices");
  const initial = {
    ...configuration,
    agent_source: { kind: "agent", id: "agent-one" },
    project_id: "project-one",
    working_directory_mode: "coordinator",
    local_roots: ["/original", "/default"],
    environment_bindings: [],
    default_environment: "workspace-2",
  } satisfies Schema<"ThreadConfigurationView">;
  const save = vi
    .fn()
    .mockRejectedValueOnce(
      new ApiError(
        "Configuration changed",
        409,
        "thread_configuration_conflict",
      ),
    )
    .mockResolvedValueOnce(undefined);
  const refresh = vi.fn().mockResolvedValue({
    ...initial,
    version: 2,
    local_roots: ["/updated"],
    default_environment: "workspace",
  });
  const user = userEvent.setup();
  render(
    <SavedEnvironments
      configuration={initial}
      coordinatorThreadId="coordinator-one"
      active
      disabled={false}
      save={save}
      refresh={refresh}
    />,
    { wrapper: harness({ GET: vi.fn(async () => ({ data: [] })) }) },
  );
  await user.click(screen.getByRole("button", { name: "Environments" }));
  expect(screen.getByText("Applies to next run")).toBeTruthy();
  const source = screen.getByRole("group", {
    name: "Working directory source",
  });
  expect(
    within(source)
      .getAllByRole("button")
      .map((button) => button.textContent),
  ).toEqual(["Follow Coordinator", "Follow Project", "Custom"]);
  expect(
    within(source).getByRole("button", {
      name: "Follow Coordinator",
      pressed: true,
    }),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Add folder" })).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Add remote environment" }),
  ).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Default folder" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Edit directory 1" }));
  const path = screen.getByRole("textbox", { name: "Server directory" });
  await user.clear(path);
  await user.type(path, "/edited{Enter}");
  expect(
    within(source).getByRole("button", { name: "Custom", pressed: true }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Save" }));
  const patch = {
    working_directory_mode: "custom",
    local_roots: ["/edited", "/default"],
    environment_bindings: [],
    default_environment: "workspace-2",
  };
  expect(save).toHaveBeenCalledWith(1, patch);
  await screen.findByText("Latest selections - version 2");
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(save).toHaveBeenCalledOnce();
  await user.click(screen.getByRole("button", { name: "Keep my edits" }));
  expect(save).toHaveBeenCalledOnce();
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(save).toHaveBeenCalledWith(2, patch);
});

it.each(["composer", "details"])(
  "keeps an edited custom bundle when the latest %s settings follow Project",
  async (surface) => {
    const initial = {
      ...configuration,
      agent_source: { kind: "agent", id: "agent-one" },
      project_id: "project-one",
      working_directory_mode: "custom",
      environment_bindings: [],
      local_roots: ["/original", "/second"],
      default_environment: "workspace-2",
    } satisfies Schema<"ThreadConfigurationView">;
    const latest = {
      ...initial,
      version: 2,
      working_directory_mode: "project",
      local_roots: ["/concurrent"],
      default_environment: "workspace",
    } satisfies Schema<"ResolvedThreadConfiguration">;
    const conflict = new ApiError(
      "Changed concurrently",
      409,
      "thread_configuration_conflict",
    );
    const save = vi
      .fn()
      .mockRejectedValueOnce(conflict)
      .mockResolvedValueOnce(undefined);
    const PATCH = vi.fn(async (_, { body }) => {
      await save(body.expected_version, body.patch);
      return {
        data: {
          thread_id: "one",
          configuration: { ...latest, ...body.patch, version: 3 },
        },
      };
    });
    const GET = vi.fn(async (path) => ({
      data: path.endsWith("/configuration")
        ? { next_run: { configuration: latest } }
        : path === "/api/selectors"
          ? {
              agents: [],
              environments: [],
              mcp_servers: [],
              harness_plugins: [],
              environment_run_extensions: [],
            }
          : [],
    }));
    const wrapper = harness({ GET, PATCH });
    const user = userEvent.setup();
    const { SavedEnvironments } = await import("./thread-run-choices");
    if (surface === "composer") {
      render(
        <SavedEnvironments
          configuration={initial}
          active
          disabled={false}
          save={save}
          refresh={async () => latest}
        />,
        { wrapper },
      );
      await user.click(screen.getByRole("button", { name: "Environments" }));
    } else {
      render(<ThreadSelections threadId="one" configuration={initial} />, {
        wrapper,
      });
      await user.click(screen.getByText("Change settings for the next run"));
    }
    const saveName = surface === "composer" ? "Save" : "Save for next run";
    await user.click(screen.getByRole("button", { name: "Edit directory 1" }));
    const path = screen.getByRole("textbox", { name: "Server directory" });
    await user.clear(path);
    await user.type(path, "/edited{Enter}");
    await user.click(screen.getByRole("button", { name: saveName }));
    if (surface === "details")
      await user.click(
        await screen.findByRole("button", { name: "Refresh settings" }),
      );
    await user.click(
      await screen.findByRole("button", { name: "Keep my edits" }),
    );
    expect(
      screen.getByRole("button", { name: "Custom", pressed: true }),
    ).toBeTruthy();
    expect(screen.getByTitle("/edited")).toBeTruthy();
    expect(screen.getByTitle("/second")).toBeTruthy();
    expect(save).toHaveBeenCalledOnce();
    await user.click(screen.getByRole("button", { name: saveName }));
    await waitFor(() =>
      expect(save).toHaveBeenLastCalledWith(2, {
        working_directory_mode: "custom",
        local_roots: ["/edited", "/second"],
        environment_bindings: [],
        default_environment: "workspace-2",
      }),
    );
  },
);

it("saves a creation local mode without snapshotting followed directories", async () => {
  const { RunEnvironments } = await import("./thread-run-choices");
  const onChange = vi.fn();
  const user = userEvent.setup();
  render(
    <RunEnvironments
      configuration={{
        ...configuration,
        working_directory_mode: "project",
        local_roots: ["/shared"],
      }}
      catalog={{
        agents: [],
        models: [],
        harness_plugins: [],
        environment_run_extensions: [],
        mcp_servers: [],
        environments: [
          {
            profile_id: "environment-sandbox",
            name: "Sandbox",
            mode: "sandbox",
            description: "Restricted",
            provider_key: "envd",
            release_owned: true,
            canonical_host_paths: true,
          },
        ],
      }}
      onChange={onChange}
      disabled={false}
    />,
    { wrapper: harness({ GET: vi.fn(async () => ({ data: [] })) }) },
  );
  await user.click(screen.getByRole("button", { name: "Environments" }));
  await user.click(screen.getByRole("combobox", { name: "Local mode" }));
  await user.click(screen.getByRole("option", { name: "Sandbox" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(onChange).toHaveBeenCalledExactlyOnceWith({
    environment_profile_id: "environment-sandbox",
  });
});

it("extends on question activity at a bounded rate and on demand without clearing drafts", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "performance"] });
  const timedBatch = {
    ...batch,
    expires_at: "2026-01-01T00:00:20Z",
    server_time: "2026-01-01T00:00:00Z",
    can_extend: true,
  };
  let finishAuto: (value: object) => void = () => {};
  let finishManual: (value: object) => void = () => {};
  const POST = vi
    .fn()
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishAuto = resolve;
        }),
    )
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishManual = resolve;
        }),
    );
  const reconcile = vi.fn();
  const form = (value: Schema<"DecisionBatchView">) => (
    <DecisionForm threadId="one" batch={value} reconcile={reconcile} />
  );
  const view = render(form(timedBatch), { wrapper: harness({ POST }) });
  try {
    const left = screen.getByRole<HTMLInputElement>("radio", {
      name: "Left Choose left",
    });
    fireEvent.click(left);
    expect(POST).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(11_000));
    const right = screen.getByRole<HTMLInputElement>("radio", {
      name: "Right Choose right",
    });
    fireEvent.click(right);
    const extend = screen.getByRole<HTMLButtonElement>("button", {
      name: "Extend time",
    });
    expect(extend.getAttribute("aria-busy")).toBeNull();
    expect(extend.getAttribute("aria-disabled")).toBeNull();
    expect(extend.disabled).toBe(false);
    fireEvent.click(extend); // Manual action shares the in-flight guard, not the spinner.
    expect(POST).toHaveBeenCalledTimes(1);
    expect(POST).toHaveBeenCalledWith(
      "/api/threads/{thread_id}/decisions/extend",
      {
        params: { path: { thread_id: "one" } },
        body: { continuation_id: batch.continuation_id },
      },
    );
    await act(async () => {
      finishAuto({
        data: {
          ...timedBatch,
          expires_at: "2026-01-01T00:00:31Z",
          server_time: "2026-01-01T00:00:11Z",
        },
      });
    });
    fireEvent.click(left);
    expect(POST).toHaveBeenCalledTimes(1);

    fireEvent.click(extend);
    expect(POST).toHaveBeenCalledTimes(2);
    expect(extend.getAttribute("aria-busy")).toBe("true");
    view.rerender(
      form({
        ...timedBatch,
        expires_at: "2026-01-01T00:00:38Z",
        server_time: "2026-01-01T00:00:11Z",
        can_extend: false,
      }),
    );
    await act(async () => {
      finishManual({ data: timedBatch });
    }); // Stale POST response after a newer read.
    expect(screen.getByText(/27 seconds left/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Extend time" })).toBeNull();
    expect(left.checked).toBe(true);
    view.rerender(
      form({
        ...timedBatch,
        expires_at: null,
        server_time: null,
        can_extend: false,
      }),
    );
    expect(screen.queryByText(/seconds? left/)).toBeNull();
    expect(left.checked).toBe(true);
    expect(POST).toHaveBeenCalledTimes(2);
  } finally {
    view.unmount();
    vi.useRealTimers();
  }
});

it("clears a manual-extension error when a newer deadline is observed", async () => {
  const timedBatch = {
    ...batch,
    expires_at: "2026-01-01T00:00:20Z",
    server_time: "2026-01-01T00:00:00Z",
    can_extend: true,
  };
  const POST = vi
    .fn()
    .mockRejectedValue(new Error("Extension could not be confirmed"));
  const reconcile = vi.fn();
  const form = (value: Schema<"DecisionBatchView">) => (
    <DecisionForm threadId="one" batch={value} reconcile={reconcile} />
  );
  const { rerender } = render(form(timedBatch), { wrapper: harness({ POST }) });
  fireEvent.click(screen.getByRole("button", { name: "Extend time" }));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Extension could not be confirmed",
  );
  expect(reconcile).toHaveBeenCalledOnce();
  rerender(form({ ...timedBatch, server_time: "2026-01-01T00:00:01Z" }));
  expect(screen.getByRole("alert")).toBeTruthy();
  rerender(
    form({
      ...timedBatch,
      expires_at: "2026-01-01T00:00:21Z",
      server_time: "2026-01-01T00:00:01Z",
    }),
  );
  expect(screen.queryByRole("alert")).toBeNull();
});
