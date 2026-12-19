// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../service-client";
import { ConnectionDetails } from "./editor";

const http = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PATCH: vi.fn(),
}));
vi.mock("../../auth/context", () => ({
  useAuth: () => ({ data: { user: { value: { id: "usr_test" } } } }),
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({ workspace: { id: "ws_test" }, can: () => true }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
vi.mock("../connectors/setup", () => ({ ConnectionSetup: () => null }));
vi.mock("../mcp/tools", () => ({ MCPTools: () => null }));
vi.mock("../../shared/resource-modal-title", () => ({
  ResourceModalTitle: () => "Connection",
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("submits a renamed Connection from the bottom action row", async () => {
  const user = userEvent.setup();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const resource = {
    id: "connection_test",
    workspace_id: "ws_test",
    name: "Test connection",
    type: "mcp",
    status: "ready",
    enabled: true,
    version: 2,
    auth: "none",
    config: { url: "https://mcp.example" },
    credential_configured: false,
  };
  cache.setQueryData(["connections", "ws_test", resource.id], resource);
  http.PATCH.mockResolvedValue({
    data: { ...resource, name: "Renamed", version: 3 },
    response: new Response(),
  });
  http.GET.mockResolvedValue({
    data: { ...resource, name: "Renamed", version: 3 },
    response: new Response(),
  });
  render(
    <QueryClientProvider client={cache}>
      <ConnectionDetails
        connectionId={resource.id}
        onClose={vi.fn()}
        onCleanup={vi.fn()}
      />
    </QueryClientProvider>,
  );
  const name = await screen.findByRole("textbox", { name: "Name" });
  expect(screen.queryByText("Connection actions")).toBeNull();
  await user.clear(name);
  await user.type(name, "Renamed");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(http.PATCH).toHaveBeenCalledWith(
      "/api/v1/connections/{connection_id}",
      {
        params: {
          path: { connection_id: "connection_test" },
        },
        headers: { "If-Match": '"connection_test:2"' },
        body: { name: "Renamed" },
      },
    ),
  );
  cache.clear();
});

it("updates MCP instruction trust without saving an unrelated name draft", async () => {
  const user = userEvent.setup();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const resource = {
    id: "connection_test",
    workspace_id: "ws_test",
    name: "Test connection",
    type: "mcp",
    status: "ready",
    enabled: true,
    version: 2,
    auth: "headers",
    config: {
      url: "https://mcp.example",
      tools: ["search"],
      headers: ["x-key"],
    },
    credential_configured: true,
  };
  const config = { ...resource.config, authority: "user" };
  const updated = { ...resource, config, version: 3 };
  cache.setQueryData(["connections", "ws_test", resource.id], resource);
  http.PATCH.mockResolvedValue({ data: updated, response: new Response() });
  http.GET.mockResolvedValue({ data: updated, response: new Response() });
  render(
    <QueryClientProvider client={cache}>
      <ConnectionDetails
        connectionId={resource.id}
        onClose={vi.fn()}
        onCleanup={vi.fn()}
      />
    </QueryClientProvider>,
  );
  const name = screen.getByRole<HTMLInputElement>("textbox", { name: "Name" });
  await user.type(name, " draft");
  const trust = screen.getByRole("combobox", {
    name: "Server instructions",
  });
  await user.click(trust);
  await user.click(await screen.findByRole("option", { name: "User context" }));
  await user.click(
    screen.getByRole("button", { name: "Save server instructions setting" }),
  );
  await waitFor(() =>
    expect(http.PATCH).toHaveBeenCalledWith(
      "/api/v1/connections/{connection_id}",
      {
        params: { path: { connection_id: resource.id } },
        headers: { "If-Match": '"connection_test:2"' },
        body: { config },
      },
    ),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole("button", {
        name: "Save server instructions setting",
      }),
    ).toBeNull(),
  );
  expect(name.value).toBe("Test connection draft");
  expect(trust.textContent).toContain("User context");
  const renamed = { ...updated, name: "Test connection draft", version: 4 };
  http.PATCH.mockResolvedValue({ data: renamed, response: new Response() });
  http.GET.mockResolvedValue({ data: renamed, response: new Response() });
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(http.PATCH).toHaveBeenLastCalledWith(
      "/api/v1/connections/{connection_id}",
      {
        params: { path: { connection_id: resource.id } },
        headers: { "If-Match": '"connection_test:3"' },
        body: { name: "Test connection draft" },
      },
    ),
  );
  cache.clear();
});

const editableConnection = {
  id: "connection_test",
  workspace_id: "ws_test",
  name: "Shared tools",
  type: "mcp",
  status: "ready",
  enabled: true,
  version: 2,
  auth: "none",
  config: { url: "https://mcp.example", tools: ["search"] },
  credential_configured: false,
};

function openEditableConnection() {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const key = ["connections", "ws_test", editableConnection.id];
  cache.setQueryData(key, editableConnection);
  render(
    <QueryClientProvider client={cache}>
      <ConnectionDetails
        connectionId={editableConnection.id}
        onClose={vi.fn()}
        onCleanup={vi.fn()}
      />
    </QueryClientProvider>,
  );
  return { cache, key, user: userEvent.setup() };
}

it.each(["name", "authority", "prefix"] as const)(
  "rejects a stale draft of %s after a background refresh",
  async (field) => {
    const { cache, key, user } = openEditableConnection();
    const name = screen.getByRole<HTMLInputElement>("textbox", {
      name: "Name",
    });
    const choice = (name: string) => screen.getByRole("combobox", { name });
    const saveLabel =
      field === "authority" ? "Save server instructions setting" : "Save";
    const saveButton = () => screen.getByRole("button", { name: saveLabel });
    if (field === "name") {
      await user.clear(name);
      await user.type(name, "My draft");
    } else {
      const [label, option] =
        field === "authority"
          ? ["Server instructions", "User context"]
          : ["Tool prefix", "None (raw names)"];
      await user.click(choice(label));
      await user.click(await screen.findByRole("option", { name: option }));
    }

    const latest = {
      ...editableConnection,
      name: field === "name" ? "Changed elsewhere" : editableConnection.name,
      enabled: false,
      config: { ...editableConnection.config, tools: ["lookup"] },
      version: 3,
    };
    let remote = latest;
    http.GET.mockImplementation(async () => ({
      data: remote,
      response: new Response(),
    }));
    http.PATCH.mockImplementation(async (_path, { headers }) => {
      if (headers["If-Match"] !== `"connection_test:${remote.version}"`)
        throw new ApiError(412, "precondition_failed", "Changed", {}, null);
      remote = { ...remote, name: "New edit", version: 4 };
      return { data: remote, response: new Response() };
    });
    await act(async () => {
      await cache.refetchQueries({ queryKey: key });
    });
    await screen.findByRole("button", { name: "Enable" });
    await user.click(saveButton());
    await screen.findByText("This resource changed");
    expect(http.PATCH).toHaveBeenCalledExactlyOnceWith(
      "/api/v1/connections/{connection_id}",
      {
        params: { path: { connection_id: editableConnection.id } },
        headers: { "If-Match": '"connection_test:2"' },
        body:
          field === "name"
            ? { name: "My draft" }
            : {
                config: {
                  ...editableConnection.config,
                  ...(field === "authority"
                    ? { authority: "user" }
                    : { tool_prefix: false }),
                },
              },
      },
    );
    expect(remote).toBe(latest);
    if (field === "name") expect(name.value).toBe("My draft");
    if (field === "authority")
      expect(choice("Server instructions").textContent).toBe("User context");
    if (field === "prefix")
      expect(choice("Tool prefix").textContent).toBe("None (raw names)");
    await user.click(saveButton());
    expect(http.PATCH).toHaveBeenCalledOnce();

    if (field === "name") {
      http.GET.mockRejectedValueOnce(new Error("Temporarily offline"));
      await user.click(screen.getByRole("button", { name: "Reload" }));
      await screen.findByText("Temporarily offline");
      expect(name.value).toBe("My draft");
    }
    await user.click(screen.getByRole("button", { name: "Reload" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: saveLabel })).toBeNull(),
    );
    expect(name.value).toBe(latest.name);
    await user.clear(name);
    await user.type(name, "New edit");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(http.PATCH).toHaveBeenLastCalledWith(
        "/api/v1/connections/{connection_id}",
        {
          params: { path: { connection_id: editableConnection.id } },
          headers: { "If-Match": '"connection_test:3"' },
          body: { name: "New edit" },
        },
      ),
    );
    cache.clear();
  },
);

it("keeps a name typed during a pending save and uses the acknowledged version", async () => {
  const { cache, key, user } = openEditableConnection();
  const name = screen.getByRole<HTMLInputElement>("textbox", { name: "Name" });
  const saved = { ...editableConnection, name: "First edit", version: 3 };
  const latest = { ...saved, name: "Changed elsewhere", version: 4 };
  let finishSave!: (value: { data: typeof saved }) => void;
  const pendingSave = new Promise<{ data: typeof saved }>((resolve) => {
    finishSave = resolve;
  });
  http.PATCH.mockReturnValueOnce(pendingSave).mockRejectedValueOnce(
    new ApiError(412, "precondition_failed", "Changed", {}, null),
  );
  http.GET.mockResolvedValue({ data: latest, response: new Response() });
  await user.clear(name);
  await user.type(name, "First edit");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(http.PATCH).toHaveBeenCalledOnce());
  await user.clear(name);
  await user.type(name, "Next edit");
  await act(async () => {
    await cache.refetchQueries({ queryKey: key });
  });
  await screen.findByText(latest.name);
  await act(async () => finishSave({ data: saved }));
  await waitFor(() =>
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Save" }).disabled,
    ).toBe(false),
  );
  expect(name.value).toBe("Next edit");
  expect(screen.getByText(latest.name)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("This resource changed");
  expect(http.PATCH).toHaveBeenLastCalledWith(
    "/api/v1/connections/{connection_id}",
    {
      params: { path: { connection_id: editableConnection.id } },
      headers: { "If-Match": '"connection_test:3"' },
      body: { name: "Next edit" },
    },
  );
  cache.clear();
});

for (const kind of ["connector", "mcp"] as const) {
  for (const action of ["Enable", "Revoke authorization"]) {
    it(`${kind} ${action} follows a refreshed resource version without remounting`, async () => {
      const user = userEvent.setup();
      const cache = new QueryClient({
        defaultOptions: { queries: { retry: false, staleTime: Infinity } },
      });
      const resource = {
        id: "connection_test",
        workspace_id: "ws_test",
        name: "Test connection",
        status: "ready",
        enabled: false,
        version: 2,
        ...(kind === "connector"
          ? {
              type: "composio",
              auth: "account",
              connector_provider_id: "cprov_test",
              config: { app: "github", actions: ["GITHUB_GET_REPO"] },
            }
          : {
              type: "mcp",
              auth: "bearer",
              config: { url: "https://mcp.example" },
            }),
        credential_configured: true,
        authorization_pending: false,
      };
      const queryKey = ["connections", "ws_test", resource.id];
      cache.setQueryData(queryKey, resource);
      http.GET.mockResolvedValue({
        data: { ...resource, version: 3 },
        response: new Response(),
      });
      const updated = { ...resource, version: 4, failure: null };
      http.PATCH.mockResolvedValue({
        data: { ...updated, enabled: true },
        response: new Response(),
      });
      http.POST.mockResolvedValue({
        data: { ...updated, remote_revocation: "skipped" },
        response: new Response(),
      });
      const onCleanup = vi.fn();
      render(
        <QueryClientProvider client={cache}>
          <ConnectionDetails
            connectionId={resource.id}
            onClose={vi.fn()}
            onCleanup={onCleanup}
          />
        </QueryClientProvider>,
      );
      await screen.findByRole("button", { name: "Connection actions" });
      if (kind === "mcp" && action === "Enable") {
        await user.clear(screen.getByRole("textbox", { name: "Name" }));
        await user.type(
          screen.getByRole("textbox", { name: "Name" }),
          "Unsaved name",
        );
        await user.click(screen.getByRole("tab", { name: "Authorization" }));
        await user.click(screen.getByRole("tab", { name: "Details" }));
        expect(
          screen.getByRole<HTMLInputElement>("textbox", { name: "Name" }).value,
        ).toBe("Unsaved name");
      }
      await act(async () => {
        cache.setQueryData(queryKey, { ...resource, version: 3 });
      });
      await user.click(
        screen.getByRole("button", { name: "Connection actions" }),
      );
      await user.click(await screen.findByRole("menuitem", { name: action }));
      await user.click(
        screen.getByRole("button", {
          name:
            action === "Revoke authorization"
              ? "Revoke authorization"
              : `${action} connection`,
        }),
      );
      const request = {
        params: {
          path: { connection_id: resource.id },
        },
        headers: { "If-Match": '"connection_test:3"' },
      };
      if (action === "Revoke authorization") {
        await waitFor(() =>
          expect(http.POST).toHaveBeenCalledWith(
            "/api/v1/connections/{connection_id}/revoke",
            request,
          ),
        );
        expect(onCleanup).toHaveBeenCalledWith("skipped");
      } else
        // Availability is a field of the connection, changed like its name.
        await waitFor(() =>
          expect(http.PATCH).toHaveBeenCalledWith(
            "/api/v1/connections/{connection_id}",
            { ...request, body: { enabled: true } },
          ),
        );
      cache.clear();
    });
  }
}

it("offers no revoke for a connection without a credential", async () => {
  const user = userEvent.setup();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const resource = {
    id: "connection_test",
    workspace_id: "ws_test",
    name: "Test connection",
    type: "mcp",
    status: "ready",
    enabled: true,
    version: 2,
    auth: "none",
    config: { url: "https://mcp.example" },
    credential_configured: false,
    last_test: null,
  };
  cache.setQueryData(["connections", "ws_test", resource.id], resource);
  render(
    <QueryClientProvider client={cache}>
      <ConnectionDetails
        connectionId={resource.id}
        onClose={vi.fn()}
        onCleanup={vi.fn()}
      />
    </QueryClientProvider>,
  );
  expect(
    await screen.findByText("No check has run for this connection."),
  ).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Connection actions" }));
  expect(
    await screen.findByRole("menuitem", { name: "Disable" }),
  ).not.toBeNull();
  expect(
    screen.queryByRole("menuitem", { name: "Revoke authorization" }),
  ).toBeNull();
  cache.clear();
});

it("shows the persisted outcome of the last check", async () => {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  const resource = {
    id: "connection_test",
    workspace_id: "ws_test",
    name: "Test connection",
    type: "mcp",
    status: "ready",
    enabled: true,
    version: 2,
    auth: "none",
    config: { url: "https://mcp.example" },
    credential_configured: false,
    last_test: {
      connection_version: 2,
      status: "failed",
      message: "The server did not answer in time",
      tested_at: "2026-09-12T00:00:00Z",
    },
  };
  cache.setQueryData(["connections", "ws_test", resource.id], resource);
  render(
    <QueryClientProvider client={cache}>
      <ConnectionDetails
        connectionId={resource.id}
        onClose={vi.fn()}
        onCleanup={vi.fn()}
      />
    </QueryClientProvider>,
  );
  expect(
    await screen.findByText("The server did not answer in time"),
  ).not.toBeNull();
  expect(
    document.querySelector('[data-state="failed"]')?.textContent,
  ).toBeTruthy();
  cache.clear();
});

it.each([false, true])(
  "cancels a pending flow with existing credential=%s using the correct consequence",
  async (credential) => {
    const user = userEvent.setup();
    const cache = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    const resource = {
      id: "connection_test",
      workspace_id: "ws_test",
      name: "Pending account",
      type: "composio",
      auth: "account",
      connector_provider_id: "cprov_test",
      config: { app: "github", actions: ["GITHUB_GET_REPO"] },
      status: credential ? "ready" : "pending",
      enabled: true,
      version: 2,
      credential_configured: credential,
      authorization_pending: true,
    };
    cache.setQueryData(["connections", "ws_test", resource.id], resource);
    http.GET.mockResolvedValue({ data: resource, response: new Response() });
    http.POST.mockResolvedValue({
      data: {
        ...resource,
        status: "pending",
        credential_configured: false,
        authorization_pending: false,
        remote_revocation: "skipped",
      },
      response: new Response(),
    });
    const onCleanup = vi.fn();
    render(
      <QueryClientProvider client={cache}>
        <ConnectionDetails
          connectionId={resource.id}
          onClose={vi.fn()}
          onCleanup={onCleanup}
        />
      </QueryClientProvider>,
    );
    if (credential) {
      expect(
        await screen.findByText("Reauthorization in progress"),
      ).toBeTruthy();
      expect(screen.getByText("Connected")).toBeTruthy();
    } else expect(await screen.findByText("Authorizing")).toBeTruthy();
    await user.click(
      screen.getByRole("button", { name: "Connection actions" }),
    );
    const label = credential ? "Revoke authorization" : "Cancel authorization";
    await user.click(await screen.findByRole("menuitem", { name: label }));
    expect(http.POST).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: label }));
    await waitFor(() =>
      expect(onCleanup).toHaveBeenCalledWith(
        credential ? "skipped" : "cancelled",
      ),
    );
    expect(http.POST).toHaveBeenCalledWith(
      "/api/v1/connections/{connection_id}/revoke",
      {
        params: { path: { connection_id: resource.id } },
        headers: { "If-Match": '\"connection_test:2\"' },
      },
    );
    cache.clear();
  },
);
