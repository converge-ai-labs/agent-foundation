// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { Schema } from "../../shared/api";
import { ConnectionSetup } from "./setup";
import { subscriptionStore } from "./event-drafts";
const mocks = vi.hoisted(() => ({
  POST: vi.fn(),
  GET: vi.fn(),
  PATCH: vi.fn(),
  start: vi.fn(),
}));
vi.mock("../../auth/context", () => ({
  useAuth: () => ({ data: { user: { value: { id: "usr_test" } } } }),
  useClient: () => ({
    http: { POST: mocks.POST, GET: mocks.GET, PATCH: mocks.PATCH },
    workspace: () => ({ POST: mocks.POST, GET: mocks.GET, PATCH: mocks.PATCH }),
  }),
}));
vi.mock("../connections/authorization-context", () => ({
  startBrowserAuthorization: mocks.start,
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    can: () => true,
    basePath: "/workspace/design",
    workspace: { id: "ws_test", name: "Design" },
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { total?: number }) =>
      key.replace("{{total}}", String(options?.total)),
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  sessionStorage.clear();
});
const setup = { auth_config_id: "ac_test", toolkit_version: "20260903_01" };
const connection: Schema["Connection"] = {
  id: "conn_test",
  organization_id: "org_test",
  workspace_id: "ws_test",
  type: "composio",
  name: "GitHub",
  config: { app: "github", actions: ["GITHUB_GET_REPO"], setup },
  auth: "account",
  connector_provider_id: "cprov_test",
  status: "pending",
  failure: null,
  credential_configured: false,
  client_secret_configured: false,
  authorization_pending: false,
  last_test: null,
  enabled: true,
  archived: false,
  version: 1,
  created_by_id: "usr_test",
  updated_by_id: "usr_test",
  created_at: "2026-09-12T00:00:00Z",
  updated_at: "2026-09-12T00:00:00Z",
};
const connector: Schema["ConnectorApp"] = {
  key: "github",
  name: "GitHub",
  description: null,
  logo_url: null,
  unavailable_reason: null,
  authentication_methods: ["OAUTH2"],
  setup_schema: {
    type: "object",
    properties: {
      auth_config_id: { const: "ac_test" },
      toolkit_version: { const: "20260903_01" },
    },
    required: ["auth_config_id", "toolkit_version"],
  },
};
const provider: Schema["Provider"] = {
  id: "cprov_test",
  organization_id: "org_test",
  workspace_id: "ws_test",
  type: "composio",
  name: "Composio",
  config: {},
  credential_configured: true,
  header_names: [],
  enabled: true,
  version: 1,
  created_by_id: "usr_test",
  updated_by_id: "usr_test",
  created_at: "2026-09-12T00:00:00Z",
  updated_at: "2026-09-12T00:00:00Z",
};
const action = (name: string): Schema["ToolInfo"] => ({
  name,
  description: null,
  input_schema: {},
});
function mount(
  resource?: Schema["Connection"],
  {
    app = connector,
    actions = [action("GITHUB_GET_REPO")],
    events = [],
    configured = true,
  }: {
    app?: Schema["ConnectorApp"];
    actions?: Schema["ToolInfo"][];
    events?: Schema["EventType"][];
    configured?: boolean;
  } = {},
) {
  mocks.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/event-types")
      ? { items: events }
      : path.endsWith("/event-webhook")
        ? { configured, version: 1, url: "https://events.example/callback" }
        : path.endsWith("/apps/{app}/actions")
          ? { items: actions, next_cursor: null }
          : path.endsWith("/apps/{app}")
            ? app
            : (resource ?? connection),
    response: new Response(),
  }));
  mocks.PATCH.mockImplementation(async () => ({
    data: { ...(resource ?? connection), version: 9 },
    response: new Response(),
  }));
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
      }
    >
      {resource ? (
        <ConnectionSetup connection={resource} />
      ) : (
        <ConnectionSetup connector={connector} provider={provider} />
      )}
    </QueryClientProvider>,
  );
}
it("saves fixed setup options with the configuration before the common browser authorization", async () => {
  mount(connection);
  expect(screen.queryByRole("textbox", { name: "toolkit_version" })).toBeNull();
  await userEvent.click(
    await screen.findByRole("button", { name: "Authorize connection" }),
  );
  await waitFor(() =>
    expect(mocks.start).toHaveBeenCalledWith(
      expect.anything(),
      { ...connection, version: 9 },
      "/workspace/design",
    ),
  );
  expect(mocks.PATCH).toHaveBeenCalledWith(
    "/api/v1/connections/{connection_id}",
    {
      params: { path: { connection_id: "conn_test" } },
      headers: { "If-Match": '"conn_test:1"' },
      body: { config: connection.config },
    },
  );
});
it("keeps scopes collapsed until inspected and submits the selected configuration", async () => {
  mount(connection, {
    app: {
      ...connector,
      setup_schema: {
        ...connector.setup_schema,
        properties: {
          toolkit_version: { const: setup.toolkit_version },
          auth_config_id: {
            type: "string",
            oneOf: [
              {
                const: "ac_test",
                title: "OAuth 2.0",
                description: "Composio managed",
                "x-config-name": "Team",
                "x-permission-scopes": ["comments:write", "files:read", "repo"],
              },
              {
                const: "ac_other",
                title: "OAuth 2.0",
                description: "Custom app",
                "x-config-name": "Personal",
                "x-permission-scopes": ["files:read"],
              },
            ],
          },
        },
      },
    },
  });
  const disclosure = await screen.findByRole("button", {
    name: "Permission scopes (3)",
  });
  expect(disclosure.getAttribute("aria-expanded")).toBe("false");
  await userEvent.click(disclosure);
  expect(screen.getByText("comments:write")).toBeTruthy();
  await userEvent.click(
    screen.getByRole("button", { name: "Read access (1)" }),
  );
  expect(screen.getByText("files:read")).toBeTruthy();
  await userEvent.click(
    screen.getByRole("button", { name: "Other permissions (1)" }),
  );
  expect(screen.getByText("repo")).toBeTruthy();
  await userEvent.click(
    screen.getByRole("combobox", { name: "Authorization method" }),
  );
  await userEvent.click(
    screen.getByRole("option", { name: /Custom app.*Personal/ }),
  );
  expect(
    screen
      .getByRole("button", { name: "Permission scopes (1)" })
      .getAttribute("aria-expanded"),
  ).toBe("false");
  await userEvent.click(
    screen.getByRole("button", { name: "Authorize connection" }),
  );
  await waitFor(() => expect(mocks.start).toHaveBeenCalledOnce());
  expect(mocks.PATCH.mock.calls[0][1].body.config.setup).toEqual({
    ...setup,
    auth_config_id: "ac_other",
  });
});
it("reauthorizes a ready account under its stable connection ID", async () => {
  const ready = { ...connection, status: "ready" as const, version: 7 };
  mount(ready);
  await userEvent.click(
    await screen.findByRole("button", { name: "Reauthorize" }),
  );
  await waitFor(() =>
    expect(mocks.start).toHaveBeenCalledWith(
      expect.anything(),
      { ...ready, version: 9 },
      expect.anything(),
    ),
  );
  expect(mocks.POST).not.toHaveBeenCalled();
});
it("creates the connection with every app action that fits, then retains it when authorization fails", async () => {
  mocks.POST.mockResolvedValue({ data: connection, response: new Response() });
  mocks.start
    .mockRejectedValueOnce(new Error("Response lost"))
    .mockResolvedValueOnce({ id: "auth_retry" });
  mount();
  await userEvent.click(await screen.findByRole("button", { name: "Connect" }));
  await screen.findByText("Response lost");
  await userEvent.click(
    screen.getByRole("button", { name: "Authorize connection" }),
  );
  await waitFor(() => expect(mocks.start).toHaveBeenCalledTimes(2));
  expect(mocks.POST).toHaveBeenCalledExactlyOnceWith("/api/v1/connections", {
    body: {
      type: "composio",
      name: "GitHub",
      config: connection.config,
      auth: "account",
      connector_provider_id: "cprov_test",
    },
  });
  expect(mocks.start.mock.calls[0][1]).toBe(connection);
  expect(mocks.start.mock.calls[1][1]).toEqual({ ...connection, version: 9 });
});
it("asks for a choice when the app offers more tools than a connection may", async () => {
  mocks.POST.mockResolvedValue({ data: connection, response: new Response() });
  mocks.start.mockReturnValue(new Promise(() => {}));
  const actions = Array.from({ length: 130 }, (_, index) =>
    action(`GITHUB_ACTION_${index}`),
  );
  mount(undefined, { actions });
  await userEvent.click(await screen.findByRole("button", { name: "Connect" }));
  await screen.findByText("Select at least one tool or event.");
  expect(mocks.POST).not.toHaveBeenCalled();
  await userEvent.click(
    screen.getByRole("checkbox", { name: "GITHUB_ACTION_1" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Connect" }));
  await waitFor(() => expect(mocks.start).toHaveBeenCalledOnce());
  expect(mocks.POST.mock.calls[0][1].body.config.actions).toEqual([
    "GITHUB_ACTION_1",
  ]);
});
it("keeps the saved tools of an existing connection", async () => {
  mount(connection, {
    actions: [action("GITHUB_GET_REPO"), action("GITHUB_LIST_ISSUES")],
  });
  const saved = await screen.findByRole("checkbox", {
    name: "GITHUB_GET_REPO",
  });
  expect(saved.getAttribute("aria-checked")).toBe("true");
  expect(
    screen
      .getByRole("checkbox", { name: "GITHUB_LIST_ISSUES" })
      .getAttribute("aria-checked"),
  ).toBe("false");
});
it("treats an app without authentication methods as unavailable", async () => {
  mount(undefined, { app: { ...connector, authentication_methods: [] } });
  await userEvent.click(await screen.findByRole("button", { name: "Connect" }));
  await screen.findByText("This connector is unavailable from its provider.");
  expect(mocks.POST).not.toHaveBeenCalled();
  expect(mocks.start).not.toHaveBeenCalled();
});

const issue: Schema["EventType"] = {
  app: "github",
  key: "GITHUB_ISSUE",
  name: "New issue",
  config_schema: {
    type: "object",
    properties: { repository: { type: "string", title: "Repository" } },
    required: ["repository"],
  },
};
it("validates event parameters, allows no tools, and saves the exact plan before leaving to authorize", async () => {
  mocks.POST.mockResolvedValue({ data: connection, response: new Response() });
  mocks.start.mockImplementation(async () => {
    expect(
      subscriptionStore("usr_test", "ws_test", connection.id).read()?.items[0]
        .body,
    ).toEqual({
      connection_id: connection.id,
      name: "New issue",
      event_type: "GITHUB_ISSUE",
      parameters: { repository: "owner/repo" },
      target: { mode: "store_only" },
    });
  });
  mount(undefined, { events: [issue] });
  await userEvent.click(
    await screen.findByRole("button", { name: "Clear tools" }),
  );
  await userEvent.click(
    await screen.findByRole("checkbox", { name: "New issue" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Connect" }));
  expect(mocks.POST).not.toHaveBeenCalled();
  await userEvent.type(
    screen.getByRole("textbox", { name: "Repository" }),
    "owner/repo",
  );
  await userEvent.click(screen.getByRole("button", { name: "Connect" }));
  await waitFor(() => expect(mocks.start).toHaveBeenCalledOnce());
  expect(mocks.POST.mock.calls[0][1].body.config.actions).toEqual([]);
  expect(mocks.POST.mock.calls.map(([path]) => path)).toEqual([
    "/api/v1/connections",
  ]);
});
it("requires the callback before starting an event-only connection", async () => {
  mount(undefined, {
    events: [{ ...issue, config_schema: {} }],
    configured: false,
  });
  await userEvent.click(
    await screen.findByRole("checkbox", { name: "New issue" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Connect" }));
  await waitFor(() =>
    expect(
      screen.getAllByText(
        "Configure the provider callback before creating subscriptions.",
      ).length,
    ).toBeGreaterThan(0),
  );
  expect(mocks.POST).not.toHaveBeenCalled();
});
it("does not navigate away if saving the subscription plan fails", async () => {
  mocks.POST.mockResolvedValue({ data: connection, response: new Response() });
  mount(undefined, { events: [{ ...issue, config_schema: {} }] });
  await userEvent.click(
    await screen.findByRole("checkbox", { name: "New issue" }),
  );
  const write = vi
    .spyOn(Storage.prototype, "setItem")
    .mockImplementation(() => {
      throw new Error("Storage is unavailable");
    });
  await userEvent.click(screen.getByRole("button", { name: "Connect" }));
  await screen.findByText("Storage is unavailable");
  expect(mocks.start).not.toHaveBeenCalled();
  write.mockRestore();
});
it("can reauthorize an event-only connection without adding tools", async () => {
  mount({ ...connection, config: { ...connection.config, actions: [] } });
  await userEvent.click(
    await screen.findByRole("button", { name: "Authorize connection" }),
  );
  await waitFor(() => expect(mocks.start).toHaveBeenCalledOnce());
  expect(mocks.PATCH.mock.calls[0][1].body.config.actions).toEqual([]);
});
