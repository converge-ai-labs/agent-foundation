import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  render,
  renderHook,
  screen,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ProvidersPage } from "./page";
import { i18n } from "../../i18n";
import { useProviderTypes } from "./kind-providers";

const state = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PATCH: vi.fn(),
  organizationWrite: true,
  hasWorkspace: true,
  manage: true,
  admin: true,
}));
vi.mock("../../auth/context", () => ({
  useClient: () => ({
    http: { GET: state.GET },
    workspace: () => ({ GET: state.GET, POST: state.POST, PATCH: state.PATCH }),
  }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: state.hasWorkspace
      ? { id: "ws_test", name: "Research", organization_id: "org_test" }
      : undefined,
    organization: { id: "org_test", name: "Acme" },
    organizationCan: () => state.organizationWrite,
    basePath: "/workspace/research",
    can: (permission: string) =>
      state.manage && (permission !== "admin" || state.admin),
  }),
}));
function Location() {
  return <output>{useLocation().search}</output>;
}
function mount(
  query = "category=web",
  kind: "workspace" | "organization" = "workspace",
) {
  render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false, gcTime: 0 } },
        })
      }
    >
      <MemoryRouter
        initialEntries={[
          `/${kind === "workspace" ? "workspace/research" : "organization"}/settings?${query}`,
        ]}
      >
        <ProvidersPage />
        <Location />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  state.GET.mockResolvedValue({ data: { items: [], next_cursor: null } });
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  HTMLElement.prototype.scrollIntoView = () => {};
});
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  vi.unstubAllGlobals();
  vi.resetAllMocks();
  state.organizationWrite = true;
  state.hasWorkspace = true;
  state.manage = true;
  state.admin = true;
});
it("restores category, then switches domains without losing workspace context", async () => {
  const user = userEvent.setup();
  mount();
  await screen.findByText("No web providers yet");
  expect(state.GET).toHaveBeenCalledWith(
    "/api/v1/web-providers",
    expect.objectContaining({
      params: { query: expect.objectContaining({ limit: 100 }) },
    }),
  );
  await user.click(screen.getByRole("tab", { name: "Connector" }));
  await screen.findByText("No connector providers yet");
  expect(screen.getByRole("status").textContent).toContain(
    "category=connectors",
  );
  expect(screen.queryByRole("combobox", { name: "Scope" })).toBeNull();
});
it("shows workspace providers without offering mutations to a read-only member", async () => {
  state.organizationWrite = false;
  state.manage = false;
  mount();
  await screen.findByText("No web providers yet");
  expect(screen.queryByRole("button", { name: "Add provider" })).toBeNull();
});

it.each([false, true])(
  "offers no manual Cloudflare setup (deployment availability: %s)",
  async (available) => {
    state.GET.mockImplementation(async (path) => ({
      data:
        path === "/api/v1/cloudflare-deployments"
          ? { available, items: [] }
          : {
              items:
                path === "/api/v1/provider-types/{kind}"
                  ? [
                      {
                        type: "cloudflare",
                        display_name: "Cloudflare Containers",
                      },
                      { type: "e2b", display_name: "E2B" },
                    ]
                  : [],
              next_cursor: null,
            },
    }));
    const user = userEvent.setup();
    mount("category=environments");
    await user.click(
      await screen.findByRole("button", { name: "Add provider" }),
    );
    await screen.findByRole("button", { name: "E2B" });
    const cloudflare = screen.queryByRole("button", {
      name: "Cloudflare Containers",
    });
    if (available) {
      await user.click(
        await screen.findByRole("button", { name: "Cloudflare Containers" }),
      );
      expect(
        screen.getByLabelText("Cloudflare API token").getAttribute("type"),
      ).toBe("password");
      expect(screen.queryByLabelText("Gateway URL")).toBeNull();
      expect(
        screen.queryByRole("button", { name: /existing gateway/i }),
      ).toBeNull();
    } else {
      expect(cloudflare).toBeNull();
      expect(
        within(screen.getByRole("dialog")).queryByText(/Cloudflare Containers/),
      ).toBeNull();
    }
  },
);

it("omits Cloudflare from the Add provider catalog for non-admins", async () => {
  state.admin = false;
  state.GET.mockImplementation(async (path) => ({
    data: {
      items:
        path === "/api/v1/provider-types/{kind}"
          ? [
              { type: "cloudflare", display_name: "Cloudflare Containers" },
              { type: "e2b", display_name: "E2B" },
            ]
          : [],
      next_cursor: null,
    },
  }));
  const user = userEvent.setup();
  mount("category=environments");
  await user.click(await screen.findByRole("button", { name: "Add provider" }));
  expect(await screen.findByRole("button", { name: "E2B" })).toBeTruthy();
  expect(
    within(screen.getByRole("dialog")).queryByText(/Cloudflare Containers/),
  ).toBeNull();
  expect(
    screen.queryByRole("button", { name: "Cloudflare Containers" }),
  ).toBeNull();
  expect(screen.queryByLabelText("Gateway URL")).toBeNull();
  expect(state.GET.mock.calls.map(([path]) => path)).not.toContain(
    "/api/v1/cloudflare-deployments",
  );
});

it("localizes built-in browser and environment type labels without refetching or rewriting cached definitions", async () => {
  const cache = new QueryClient();
  const catalog = {
    items: [
      { type: "docker", display_name: "Docker browser" },
      { type: "native", display_name: "Native browser (Linux debugging)" },
      { type: "custom", display_name: "Custom provider" },
    ],
  };
  cache.setQueryData(
    ["provider-discovery", "org_test", "ws_test", "types", "browser"],
    catalog,
  );
  const environmentCatalog = {
    items: [
      { type: "local", display_name: "Local directory (development only)" },
      { type: "custom", display_name: "Custom environment" },
    ],
  };
  cache.setQueryData(
    ["provider-discovery", "org_test", "ws_test", "types", "environment"],
    environmentCatalog,
  );
  const { result } = renderHook(
    () => ({
      browser: useProviderTypes("browser", false),
      environment: useProviderTypes("environment", false),
    }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={cache}>{children}</QueryClientProvider>
      ),
    },
  );
  expect(
    result.current.browser.data?.items.map((item) => item.display_name),
  ).toEqual(["Docker browser", "Native browser", "Custom provider"]);
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(
    result.current.browser.data?.items.map((item) => item.display_name),
  ).toEqual(["Docker 浏览器", "本机浏览器", "Custom provider"]);
  expect(
    result.current.environment.data?.items.map((item) => item.display_name),
  ).toEqual(["本地目录（仅用于开发）", "Custom environment"]);
  expect(
    cache.getQueryData([
      "provider-discovery",
      "org_test",
      "ws_test",
      "types",
      "environment",
    ]),
  ).toEqual(environmentCatalog);
  expect(
    cache.getQueryData([
      "provider-discovery",
      "org_test",
      "ws_test",
      "types",
      "browser",
    ]),
  ).toEqual(catalog);
  expect(state.GET).not.toHaveBeenCalled();
});

it("offers managed deployment with a separate write-only account token", async () => {
  state.GET.mockImplementation(async (path) => ({
    data:
      path === "/api/v1/cloudflare-deployments"
        ? { available: true, items: [] }
        : {
            items:
              path === "/api/v1/provider-types/{kind}"
                ? [
                    {
                      type: "cloudflare",
                      display_name: "Cloudflare Containers",
                      authentication: { mode: "required" },
                    },
                  ]
                : [],
            next_cursor: null,
          },
  }));
  state.POST.mockResolvedValue({ data: {} });
  const user = userEvent.setup();
  mount("category=environments");
  await user.click(await screen.findByRole("button", { name: "Add provider" }));
  await user.click(
    await screen.findByRole("button", { name: "Cloudflare Containers" }),
  );
  expect(screen.queryByLabelText("Gateway token")).toBeNull();
  await user.type(screen.getByLabelText("Name"), "Managed sandbox");
  await user.type(screen.getByLabelText("Account ID"), "A".repeat(32));
  await user.type(
    screen.getByLabelText("Cloudflare API token"),
    "write-only-fixture",
  );
  await user.click(screen.getByRole("button", { name: "Deploy provider" }));
  expect(state.POST).toHaveBeenCalledWith("/api/v1/cloudflare-deployments", {
    body: {
      name: "Managed sandbox",
      account_id: "a".repeat(32),
      api_token: "write-only-fixture",
      request_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
    },
  });
});

const managedProvider = {
  id: "ep_clf",
  type: "cloudflare",
  name: "Managed sandbox",
  managed_deployment: true,
  enabled: true,
  credential_configured: true,
  config: {},
};

const deployment = {
  id: "cfd_fixture",
  version: 7,
  provider_id: managedProvider.id,
  name: managedProvider.name,
  account_id: "a".repeat(32),
  worker_name: "a13n-env-fixture",
  endpoint: "https://fixture.example.com",
  status: "ready",
  operation: "deploy",
  stage: "complete",
  envd_version: "0.8.4",
  target_envd_version: "0.8.5",
  envd_update_available: true,
  gateway_revision: 1,
  target_gateway_revision: 2,
  target_fingerprint: "a".repeat(64),
  worker_update_available: true,
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  attempts: 0,
  max_attempts: 6,
};

function mockCloudflare(
  items: object[],
  providers = [managedProvider],
  firstPage?: object[],
) {
  state.GET.mockImplementation(async (path, options) => {
    switch (path) {
      case "/api/v1/provider-types/{kind}":
        return {
          data: {
            items: [
              {
                type: "cloudflare",
                display_name: "Cloudflare Containers",
                supports_test: true,
                configuration_schema: {},
                credential_schema: null,
                authentication: { mode: "forbidden" },
              },
            ],
          },
        };
      case "/api/v1/cloudflare-deployments":
        return {
          data:
            firstPage && !options?.params?.query?.cursor
              ? { available: true, items: firstPage, next_cursor: "page-2" }
              : { available: true, items, next_cursor: null },
        };
      case "/api/v1/environment-providers/{provider_id}":
        return {
          data: managedProvider,
          response: new Response(null, { headers: { ETag: '"ep_clf:3"' } }),
        };
      case "/api/v1/environment-providers/{provider_id}/references":
        return {
          data: {
            template_count: 1,
            environment_count: 0,
            templates: [
              {
                id: "tpl_blocker",
                name: "Blocking template",
                status: "enabled",
              },
            ],
            environments: [],
          },
        };
      default:
        return { data: { items: providers, next_cursor: null } };
    }
  });
}

it("lets a workspace writer edit and test a managed provider without loading deployment metadata", async () => {
  state.admin = false;
  mockCloudflare([deployment]);
  state.PATCH.mockResolvedValue({ data: managedProvider });
  state.POST.mockResolvedValue({ data: { status: "succeeded" } });
  const user = userEvent.setup();
  mount("category=environments");
  await user.click(await screen.findByText(managedProvider.name));
  const dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByLabelText("Name")).toBeTruthy();
  await user.click(
    within(dialog).getByRole("button", { name: "Check connection" }),
  );
  expect(state.POST).toHaveBeenCalledWith(
    "/api/v1/environment-providers/{provider_id}/test",
    { params: { path: { provider_id: managedProvider.id } } },
  );
  expect(within(dialog).queryByText("Cloudflare deployment")).toBeNull();
  expect(
    state.GET.mock.calls.some(
      ([path]) => path === "/api/v1/cloudflare-deployments",
    ),
  ).toBe(false);
  await user.clear(within(dialog).getByLabelText("Name"));
  await user.type(within(dialog).getByLabelText("Name"), "Renamed sandbox");
  await user.click(
    within(dialog).getByRole("button", { name: "Save changes" }),
  );
  expect(state.PATCH).toHaveBeenCalledWith(
    "/api/v1/environment-providers/{provider_id}",
    {
      params: { path: { provider_id: managedProvider.id } },
      headers: { "If-Match": '"ep_clf:3"' },
      body: { name: "Renamed sandbox", enabled: true },
    },
  );
});

it("finds ready deployments across pages and gives admins reference-aware removal and versioned upgrades", async () => {
  mockCloudflare(
    [deployment],
    [managedProvider],
    [{ ...deployment, id: "cfd_other", provider_id: "ep_other" }],
  );
  state.POST.mockResolvedValue({
    data: { ...deployment, status: "upgrading" },
  });
  const user = userEvent.setup();
  mount("category=environments");
  await screen.findByText("Update available");
  expect(state.GET).toHaveBeenCalledWith(
    "/api/v1/cloudflare-deployments",
    expect.objectContaining({ params: { query: { cursor: "page-2" } } }),
  );
  expect(
    screen.queryByRole("region", { name: "Cloudflare deployments" }),
  ).toBeNull();
  await user.click(screen.getByText(managedProvider.name));
  let dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByText("0.8.4 · target 0.8.5")).toBeTruthy();
  await user.click(
    within(dialog).getByRole("button", { name: "Remove deployment" }),
  );
  const confirmation = await screen.findByRole("dialog", {
    name: "Remove deployment",
  });
  expect(
    await within(confirmation).findByText("Blocking template"),
  ).toBeTruthy();
  expect(
    within(confirmation).getByRole("button", { name: "Remove deployment" }),
  ).toHaveProperty("disabled", true);
  await user.click(
    within(confirmation).getByRole("button", { name: "Cancel" }),
  );
  dialog = await screen.findByRole("dialog", {
    name: /Managed sandbox/,
  });
  await user.click(within(dialog).getByRole("button", { name: "Upgrade all" }));
  expect(state.POST).toHaveBeenCalledWith(
    "/api/v1/cloudflare-deployments/{deployment_id}/upgrade",
    {
      params: { path: { deployment_id: deployment.id } },
      headers: { "If-Match": '"cfd_fixture:7"' },
      body: {
        target: "all",
        target_fingerprint: deployment.target_fingerprint,
      },
    },
  );
});

it("keeps add available without an empty panel when a deployment is in progress", async () => {
  mockCloudflare(
    [{ ...deployment, provider_id: null, status: "deploying", stage: "image" }],
    [],
  );
  mount("category=environments");
  expect(
    await screen.findByText("Step 2 of 6 · Copying sandbox image"),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Add provider" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Stop and remove" })).toBeTruthy();
  expect(screen.queryByText("No environment providers yet")).toBeNull();
});

it("keeps an App-disabled provider inspectable and only patches its disabled flag", async () => {
  const row = {
    id: "eprov_app",
    name: "App environment",
    type: "testing_environment",
    availability: "app_disabled",
    owner_app_id: "testing.providers",
    enabled: true,
    config: { endpoint: "https://old.test" },
  };
  state.GET.mockImplementation(async (path: string) => {
    if (path === "/api/v1/environment-providers/{provider_id}")
      return {
        data: row,
        response: new Response(null, { headers: { ETag: '"eprov_app:3"' } }),
      };
    return {
      data: {
        items: path === "/api/v1/environment-providers" ? [row] : [],
        next_cursor: null,
      },
    };
  });
  state.PATCH.mockResolvedValue({ data: { ...row, enabled: false } });
  mount("category=environments");
  await userEvent.click(await screen.findByText(row.name));
  const dialog = within(await screen.findByRole("dialog"));
  expect(
    await dialog.findByText(/The App Plugin for this provider is disabled/),
  ).toBeTruthy();
  expect(dialog.queryByRole("button", { name: "Save changes" })).toBeNull();
  expect(state.PATCH).not.toHaveBeenCalled();
  await userEvent.click(dialog.getByRole("button", { name: "Disable" }));
  expect(state.PATCH).toHaveBeenCalledExactlyOnceWith(
    "/api/v1/environment-providers/{provider_id}",
    {
      params: { path: { provider_id: row.id } },
      headers: { "If-Match": '"eprov_app:3"' },
      body: { enabled: false },
    },
  );
});
