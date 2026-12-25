import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema } from "../../../shared/api";
import { initialConfig } from "../configuration";
import { AgentEditor } from "./editor";

const { http, availableConnections } = vi.hoisted(() => ({
  http: { GET: vi.fn() },
  availableConnections: [] as Schema["Connection"][],
}));
vi.mock("../../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test", settings: {} },
    organization: { id: "org_test" },
    can: () => true,
    basePath: "/workspace/test",
  }),
}));
vi.mock("../toolsets", () => ({
  AgentToolsets: () => null,
  useToolsetCatalog: () => ({}),
}));
vi.mock("../choices", () => ({
  useAgentChoices: () => ({
    isPending: false,
    data: {
      models: [],
      providers: [],
      skills: [],
      connections: availableConnections,
    },
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace("{{prefix}}", String(values?.prefix ?? "{{prefix}}")),
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  availableConnections.length = 0;
});

it("points a refused creation at the missing name, then the missing model", () => {
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(null, { status: 200 }),
  });
  const submit = vi.fn();
  const onUnnamed = vi.fn();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  const editor = (unnamed: boolean) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <AgentEditor
          id="agent-form"
          initial={initialConfig()}
          pending={false}
          error={undefined}
          unnamed={unnamed}
          onUnnamed={onUnnamed}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(editor(true));
  const form = document.getElementById("agent-form")!;

  fireEvent.submit(form);
  expect(onUnnamed).toHaveBeenCalledOnce();
  expect(screen.getByText("Choose a model.")).toBeTruthy();

  rerender(editor(false));
  fireEvent.submit(form);
  expect(onUnnamed).toHaveBeenCalledOnce();
  expect(
    document.activeElement?.closest("section")?.querySelector("h2")
      ?.textContent,
  ).toBe("Model");
  expect(submit).not.toHaveBeenCalled();
});

it("shows historical attachments as raw and attaches new connections with their default prefix", () => {
  const connection: Schema["Connection"] = {
    id: "conn_000000000000000000000001",
    organization_id: "org_test",
    workspace_id: "ws_test",
    name: "GitHub",
    type: "mcp",
    auth: "none",
    config: { url: "https://example.test/mcp", tool_prefix: "github" },
    status: "ready",
    enabled: true,
    archived: false,
    version: 1,
    credential_configured: false,
    authorization_pending: false,
    client_secret_configured: false,
    connector_provider_id: null,
    failure: null,
    last_test: null,
    created_at: "2026-11-20T00:00:00Z",
    updated_at: "2026-11-20T00:00:00Z",
    created_by_id: "usr_test",
    updated_by_id: "usr_test",
  };
  availableConnections.push(connection, {
    ...connection,
    id: "conn_000000000000000000000002",
    name: "OpenViking",
    config: { url: "https://example.test/mcp", tool_prefix: "openviking" },
  });
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(null, { status: 200 }),
  });
  const submit = vi.fn();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  for (const item of availableConnections) {
    cache.setQueryData(["connection-tool-catalog", item.id, item.version], []);
  }
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <AgentEditor
          id="connection-form"
          initial={{
            ...initialConfig(),
            model: "test-model",
            connection_tools: [{ connection_id: connection.id, tools: null }],
          }}
          pending={false}
          error={undefined}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const github = screen.getByRole("button", { name: /^GitHub/ });
  fireEvent.click(github);
  expect(
    screen.getByRole("combobox", { name: "Tool prefix" }).textContent,
  ).toBe("None (raw names)");
  fireEvent.click(github);
  fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /OpenViking/ }));
  fireEvent.keyDown(
    screen.getByRole("searchbox", { name: "Search connections" }),
    { key: "Escape" },
  );
  fireEvent.click(screen.getByRole("button", { name: /^OpenViking/ }));
  expect(
    screen.getByRole("combobox", { name: "Tool prefix" }).textContent,
  ).toBe("Connection default (openviking_*)");
  fireEvent.submit(document.getElementById("connection-form")!);
  expect(submit.mock.calls[0]?.[0]).toMatchObject({
    connection_tools: [
      { connection_id: "conn_000000000000000000000001", tool_prefix: false },
      { connection_id: "conn_000000000000000000000002", tool_prefix: true },
    ],
  });
  cache.clear();
});

it("keeps execution edits across disclosure toggles and opens invalid JSON on save", () => {
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(null, { status: 200 }),
  });
  const submit = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
      }
    >
      <MemoryRouter>
        <AgentEditor
          id="advanced-form"
          initial={{ ...initialConfig(), model: "test-model" }}
          pending={false}
          error={undefined}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const execution = screen.getByRole("button", {
    name: "Advanced",
  });
  expect(execution.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(execution);
  expect(
    screen.getByRole("combobox", { name: "Long-running tools" }).textContent,
  ).toBe("Auto");
  expect(
    screen.getByRole("combobox", { name: "When new messages arrive" })
      .textContent,
  ).toBe("Immediately");
  expect(screen.queryByText("Inherit")).toBeNull();
  fireEvent.input(
    screen.getByRole("spinbutton", { name: "Wait before backgrounding" }),
    {
      target: { value: "12" },
    },
  );
  fireEvent.click(execution);
  fireEvent.click(execution);
  expect(
    (
      screen.getByRole("spinbutton", {
        name: "Wait before backgrounding",
      }) as HTMLInputElement
    ).value,
  ).toBe("12");
  const json = execution;
  fireEvent.change(screen.getByLabelText("Configuration JSON"), {
    target: { value: "invalid" },
  });
  fireEvent.click(json);
  fireEvent.submit(document.getElementById("advanced-form")!);
  expect(json.getAttribute("aria-expanded")).toBe("true");
  expect(submit).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Configuration JSON"), {
    target: { value: "{}" },
  });
  fireEvent.submit(document.getElementById("advanced-form")!);
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({
      execution: { tools: { foreground_wait_seconds: 12 } },
    }),
    undefined,
    null,
  );
});

it("rejects duplicate execution variable names before saving the agent", () => {
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(null, { status: 200 }),
  });
  const submit = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
      }
    >
      <MemoryRouter>
        <AgentEditor
          id="variables-form"
          initial={{
            ...initialConfig(),
            model: "test-model",
            execution: { environment: { APP_MODE: "agent" } },
          }}
          pending={false}
          error={undefined}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
  fireEvent.click(screen.getByRole("button", { name: "Add variable" }));
  const names = screen.getAllByLabelText("Variable name {{number}}");
  fireEvent.change(names[1], { target: { value: "APP_MODE" } });
  fireEvent.submit(document.getElementById("variables-form")!);
  expect(submit).not.toHaveBeenCalled();
  fireEvent.change(names[1], { target: { value: "OTHER" } });
  fireEvent.submit(document.getElementById("variables-form")!);
  expect(submit).toHaveBeenCalledWith(
    expect.objectContaining({
      execution: { environment: { APP_MODE: "agent", OTHER: "" } },
    }),
    undefined,
    null,
  );
});

it("saves an opt-in background compaction policy with a percentage threshold", async () => {
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(null, { status: 200 }),
  });
  const submit = vi.fn();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  const editor = (readonly = false) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <AgentEditor
          readonly={readonly}
          id="compaction-form"
          overridden={readonly ? ["compaction_model"] : undefined}
          initial={{ model: "test", compaction_model: "summary" }}
          pending={false}
          error={undefined}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(editor());
  fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
  const toggle = screen.getByRole("switch", {
    name: "Enabled",
  });
  const threshold = screen.getByRole("spinbutton", {
    name: "Wait for compaction at",
  }) as HTMLInputElement;
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  expect(threshold.placeholder).toBe("95");
  expect(threshold.disabled).toBe(true);
  fireEvent.click(toggle);
  fireEvent.input(threshold, { target: { value: "0" } });
  fireEvent.submit(document.getElementById("compaction-form")!);
  expect(submit).not.toHaveBeenCalled();
  expect(
    screen.getByText("Enter a percentage greater than 0 and at most 100."),
  ).toBeTruthy();
  expect(threshold.getAttribute("aria-invalid")).toBe("true");
  expect(
    document.getElementById(threshold.getAttribute("aria-describedby")!)
      ?.textContent,
  ).toBe("Enter a percentage greater than 0 and at most 100.");
  fireEvent.input(threshold, { target: { value: "" } });
  expect(threshold.value).toBe("");
  expect(threshold.getAttribute("aria-invalid")).not.toBe("true");
  expect(
    screen.queryByText("Enter a percentage greater than 0 and at most 100."),
  ).toBeNull();
  fireEvent.submit(document.getElementById("compaction-form")!);
  expect(
    submit.mock.lastCall?.[0].background_compaction.blocking_threshold,
  ).toBeUndefined();
  fireEvent.input(threshold, { target: { value: "92.5" } });
  fireEvent.submit(document.getElementById("compaction-form")!);
  expect(submit.mock.lastCall?.[0]).toEqual(
    expect.objectContaining({
      background_compaction: { enabled: true, blocking_threshold: 0.925 },
    }),
  );
  fireEvent.click(toggle);
  fireEvent.submit(document.getElementById("compaction-form")!);
  expect(submit.mock.lastCall?.[0]).toEqual(
    expect.objectContaining({
      background_compaction: { enabled: false, blocking_threshold: 0.925 },
      compaction_model: "summary",
    }),
  );
  const user = userEvent.setup();
  await user.click(
    screen.getByRole("combobox", { name: "Compaction model (optional)" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "Not configured" }),
  );
  fireEvent.submit(document.getElementById("compaction-form")!);
  expect(submit.mock.lastCall?.[0].compaction_model).toBeNull();
  expect(submit.mock.lastCall?.[0].background_compaction.enabled).toBe(false);
  rerender(editor(true));
  const inspection = within(
    screen.getByRole("region", { name: "Background compaction" }),
  );
  expect(inspection.getByText("Overridden")).toBeTruthy();
  expect(inspection.queryByRole("switch")).toBeNull();
  expect(inspection.queryByRole("spinbutton")).toBeNull();
  expect(inspection.getByText("Off")).toBeTruthy();
  expect(inspection.getByText("92.5%")).toBeTruthy();
});

it.each([undefined, true])(
  "edits, saves, and inspects duplicate image references (initial: %s)",
  (saved) => {
    http.GET.mockResolvedValue({
      data: { items: [], next_cursor: null },
      response: new Response(null, { status: 200 }),
    });
    const submit = vi.fn();
    const cache = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: 0 } },
    });
    const editor = (readonly = false) => (
      <QueryClientProvider client={cache}>
        <MemoryRouter>
          <AgentEditor
            id="image-input-form"
            version={2}
            initial={{
              model: "test",
              ...(saved ? { reference_duplicate_images: saved } : {}),
            }}
            pending={false}
            error={undefined}
            readonly={readonly}
            submit={submit}
          />
        </MemoryRouter>
      </QueryClientProvider>
    );
    const { rerender } = render(editor());
    const advanced = screen.getByRole("button", { name: "Advanced" });
    fireEvent.click(advanced);
    const toggle = () =>
      screen.getByRole("switch", { name: "Reference duplicate images" });
    expect(toggle().getAttribute("aria-checked")).toBe(String(saved ?? false));
    fireEvent.click(toggle());
    expect(screen.getByText("Unsaved changes")).toBeTruthy();
    fireEvent.click(advanced);
    fireEvent.click(advanced);
    expect(toggle().getAttribute("aria-checked")).toBe(String(!saved));
    fireEvent.submit(document.getElementById("image-input-form")!);
    expect(submit.mock.lastCall?.[0].reference_duplicate_images).toBe(!saved);
    rerender(editor(true));
    const inspection = within(
      screen.getByRole("region", { name: "Image input" }),
    );
    expect(inspection.queryByRole("switch")).toBeNull();
    expect(inspection.getByText(!saved ? "On" : "Off")).toBeTruthy();
  },
);

it("saves the summarize tool selection and shows it in read-only inspection", () => {
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(null, { status: 200 }),
  });
  const submit = vi.fn();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  const editor = (readonly = false) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <AgentEditor
          readonly={readonly}
          id="summary-form"
          initial={{ model: "test", summarize: true }}
          pending={false}
          error={undefined}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(editor());
  fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
  const toggle = screen.getByRole("switch", { name: "Summarize tool" });
  expect(toggle.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(toggle);
  fireEvent.submit(document.getElementById("summary-form")!);
  expect(submit.mock.lastCall?.[0].summarize).toBe(false);
  fireEvent.click(toggle);
  fireEvent.submit(document.getElementById("summary-form")!);
  expect(submit.mock.lastCall?.[0].summarize).toBe(true);
  rerender(editor(true));
  const inspection = within(
    screen.getByRole("region", { name: "Context summary" }),
  );
  expect(inspection.queryByRole("switch")).toBeNull();
  expect(inspection.getByText("On")).toBeTruthy();
});
