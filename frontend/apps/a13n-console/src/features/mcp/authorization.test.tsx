import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../service-client";
import { ConnectionDetails } from "../connections/editor";
import type { Schema } from "../../shared/api";

const http = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PATCH: vi.fn(),
  start: vi.fn(),
}));
vi.mock("../connections/authorization-context", () => ({
  startBrowserAuthorization: http.start,
}));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    can: () => true,
    basePath: "/workspace/test",
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const pendingOAuth: Schema["Connection"] = {
  id: "conn_test",
  organization_id: "org_test",
  workspace_id: "ws_test",
  type: "mcp",
  name: "Test OAuth connection",
  config: { url: "https://mcp.example", headers: [], oauth: null },
  auth: "oauth",
  connector_provider_id: null,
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
  created_at: "2026-09-11T00:00:00Z",
  updated_at: "2026-09-11T00:00:00Z",
};

function openAuthorization(initial: Schema["Connection"]) {
  const cache = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
  const key = ["connections", initial.workspace_id, initial.id];
  cache.setQueryData(key, initial);
  render(
    <QueryClientProvider client={cache}>
      <ConnectionDetails
        connectionId={initial.id}
        onClose={vi.fn()}
        onCleanup={vi.fn()}
      />
    </QueryClientProvider>,
  );
  return { cache, key, user: userEvent.setup() };
}

function response<T>(data: T) {
  return { data, response: new Response() };
}

it("uses the saved app and refreshed version for reconnect after authorization fails", async () => {
  const saved = {
    ...pendingOAuth,
    version: 2,
    config: {
      ...pendingOAuth.config,
      oauth: {
        client_id: "my-app",
        token_endpoint_auth_method: "none" as const,
        grant_type: "authorization_code" as const,
      },
    },
  };
  const refreshed = { ...saved, version: 3 };
  http.start.mockRejectedValue(new Error("Provider unavailable"));
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/redirect-uri")
      ? { redirect_uri: "https://service.example/api/v1/connections/callback" }
      : path.endsWith("/mcp-servers")
        ? { items: [], next_cursor: null }
        : refreshed,
    response: new Response(),
  }));
  http.PATCH.mockResolvedValue({ data: saved, response: new Response() });
  const { user } = openAuthorization(pendingOAuth);
  await user.click(
    await screen.findByRole("button", { name: "Use your own OAuth app" }),
  );
  await user.type(
    await screen.findByRole("textbox", { name: "Client ID" }),
    "my-app",
  );
  await user.click(screen.getByRole("button", { name: "Save and authorize" }));
  expect(http.PATCH).toHaveBeenCalledWith(
    "/api/v1/connections/{connection_id}",
    {
      params: { path: { connection_id: "conn_test" } },
      headers: { "If-Match": '"conn_test:1"' },
      body: { config: saved.config },
    },
  );
  await waitFor(() =>
    expect(http.start).toHaveBeenCalledWith(
      expect.anything(),
      saved,
      "/workspace/test",
    ),
  );
  await user.click(await screen.findByRole("button", { name: "Authorize" }));
  await waitFor(() =>
    expect(http.start).toHaveBeenLastCalledWith(
      expect.anything(),
      refreshed,
      "/workspace/test",
    ),
  );
});

const staleVersion = new ApiError(
  412,
  "precondition_failed",
  "Changed",
  {},
  null,
);
const recovery =
  "Reload the latest version and re-enter any credentials you supplied before saving again.";
const saveCredentials = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "Save credentials" });
const reloadButton = () => screen.getByRole("button", { name: "Reload" });

it.each(["bearer", "headers"] as const)(
  "keeps a %s credential form on its original version until an explicit reload",
  async (auth) => {
    const initial = {
      ...pendingOAuth,
      auth,
      config: {
        url: "https://mcp.example",
        headers: auth === "headers" ? ["x-key"] : [],
      },
      version: 2,
    };
    const latest = {
      ...initial,
      name: "Updated server",
      config: {
        ...initial.config,
        headers: auth === "headers" ? ["x-new-key"] : [],
      },
      status: "ready" as const,
      version: 3,
    };
    const updated = { ...latest, version: 4 };
    const { user, cache, key } = openAuthorization(initial);
    const input = () =>
      auth === "headers"
        ? screen.getByLabelText<HTMLInputElement>(/^x-(new-)?key$/)
        : document.querySelector<HTMLInputElement>('input[type="password"]')!;
    let remote = latest;
    http.GET.mockImplementation(async () => response(remote));
    http.POST.mockResolvedValue(response({ status: "succeeded" }));
    http.PATCH.mockImplementation(async (_path, { headers }) => {
      if (headers["If-Match"] !== `"conn_test:${remote.version}"`)
        throw staleVersion;
      remote = updated;
      return response(updated);
    });

    await user.type(input(), "draft-only-fixture");
    await act(async () => {
      await cache.refetchQueries({ queryKey: key });
    });
    await screen.findByText(latest.name);
    expect(input().value).toBe("draft-only-fixture");
    if (auth === "headers")
      expect(screen.queryByLabelText("x-new-key")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Check connection" }));
    await waitFor(() => expect(http.POST).toHaveBeenCalledOnce());
    expect(input().value).toBe("draft-only-fixture");
    await user.click(saveCredentials());
    await screen.findByText(recovery);
    expect(http.PATCH).toHaveBeenCalledExactlyOnceWith(
      "/api/v1/connections/{connection_id}",
      {
        params: { path: { connection_id: initial.id } },
        headers: { "If-Match": '"conn_test:2"' },
        body: {
          credential:
            auth === "bearer"
              ? { token: "draft-only-fixture" }
              : { headers: { "x-key": "draft-only-fixture" } },
        },
      },
    );
    expect(input().value).toBe("");
    expect(saveCredentials().disabled).toBe(true);
    expect(remote).toBe(latest);
    expect(
      JSON.stringify(
        cache
          .getMutationCache()
          .getAll()
          .map(({ state }) => state),
      ),
    ).not.toContain("draft-only-fixture");
    http.GET.mockRejectedValueOnce(new Error("Reload failed"));
    await user.click(reloadButton());
    await screen.findByText("Reload failed");
    expect(saveCredentials().disabled).toBe(true);
    await user.click(reloadButton());
    await waitFor(() => expect(input().disabled).toBe(false));
    if (auth === "headers") expect(screen.queryByLabelText("x-key")).toBeNull();
    await user.type(input(), "replacement-fixture");
    await user.click(saveCredentials());
    await waitFor(() => expect(http.PATCH).toHaveBeenCalledTimes(2));
    expect(http.PATCH.mock.calls[1][1]).toMatchObject({
      headers: { "If-Match": '"conn_test:3"' },
      body: {
        credential:
          auth === "bearer"
            ? { token: "replacement-fixture" }
            : { headers: { "x-new-key": "replacement-fixture" } },
      },
    });
    expect(input().value).toBe("");
  },
);

it("keeps the OAuth app draft on its opened config while Reauthorize uses the live row", async () => {
  const config = {
    url: "https://mcp.example",
    oauth: {
      client_id: "old-client",
      scopes: ["read"],
      token_endpoint_auth_method: "client_secret_basic" as const,
    },
  };
  const initial = {
    ...pendingOAuth,
    name: "Shared OAuth",
    config,
    status: "ready" as const,
    client_secret_configured: true,
    version: 2,
  };
  const latest = {
    ...initial,
    name: "Updated OAuth",
    config: {
      ...config,
      oauth: { ...config.oauth, client_id: "team-client", scopes: ["write"] },
    },
    version: 3,
  };
  const updated = { ...latest, version: 4 };
  let remote = latest;
  http.GET.mockImplementation(async (path: string) =>
    response(
      path.endsWith("/redirect-uri")
        ? {
            redirect_uri: "https://service.example/api/v1/connections/callback",
          }
        : remote,
    ),
  );
  http.PATCH.mockImplementation(async (_path, { headers }) => {
    if (headers["If-Match"] !== `"conn_test:${remote.version}"`)
      throw staleVersion;
    remote = updated;
    return response(updated);
  });
  http.start.mockRejectedValue(new Error("Provider unavailable"));
  const { user, cache, key } = openAuthorization(initial);
  await user.click(screen.getByRole("tab", { name: "Authorization" }));
  await user.click(
    screen.getByRole("button", { name: "Use your own OAuth app" }),
  );
  const id = await screen.findByLabelText<HTMLInputElement>("Client ID");
  const secret = screen.getByLabelText<HTMLInputElement>("Client secret");
  expect(id.value).toBe("old-client");
  await user.clear(id);
  await user.type(id, "my-client");
  await user.type(secret, "draft-only-oauth-secret");
  await act(async () => {
    await cache.refetchQueries({ queryKey: key });
  });
  await screen.findByText(latest.name);
  await user.click(screen.getByRole("button", { name: "Reauthorize" }));
  await waitFor(() =>
    expect(http.start).toHaveBeenCalledExactlyOnceWith(
      expect.anything(),
      latest,
      "/workspace/test",
    ),
  );
  expect(id.value).toBe("my-client");
  expect(secret.value).toBe("draft-only-oauth-secret");
  await user.click(screen.getByRole("button", { name: "Save and authorize" }));
  await screen.findByText(recovery);
  expect(http.PATCH).toHaveBeenCalledExactlyOnceWith(
    "/api/v1/connections/{connection_id}",
    {
      params: { path: { connection_id: initial.id } },
      headers: { "If-Match": '"conn_test:2"' },
      body: {
        config: {
          ...config,
          oauth: {
            ...config.oauth,
            client_id: "my-client",
            grant_type: "authorization_code",
          },
        },
        client_secret: "draft-only-oauth-secret",
      },
    },
  );
  expect(remote).toBe(latest);
  expect(id.value).toBe("my-client");
  expect(secret.value).toBe("");
  expect(
    screen.getByRole<HTMLButtonElement>("button", {
      name: "Save and authorize",
    }).disabled,
  ).toBe(true);
  expect(
    screen.getByRole<HTMLButtonElement>("button", {
      name: "Use automatic setup",
    }).disabled,
  ).toBe(true);
  expect(
    JSON.stringify(
      cache
        .getMutationCache()
        .getAll()
        .map(({ state }) => state),
    ),
  ).not.toContain("draft-only-oauth-secret");
  await user.click(reloadButton());
  await waitFor(() =>
    expect(screen.getByLabelText<HTMLInputElement>("Client ID").value).toBe(
      "team-client",
    ),
  );
  await user.click(screen.getByRole("button", { name: "Use automatic setup" }));
  await waitFor(() => expect(http.PATCH).toHaveBeenCalledTimes(2));
  expect(http.PATCH.mock.calls[1][1]).toMatchObject({
    headers: { "If-Match": '"conn_test:3"' },
    body: { config: { ...latest.config, oauth: { scopes: ["write"] } } },
  });
});
