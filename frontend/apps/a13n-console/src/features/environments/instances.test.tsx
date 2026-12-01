import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";
import { EnvironmentInstances } from "./instances";
import { EnvironmentsPage } from "./page";
import { Page } from "../../shared/page";
import { ApiError } from "../../service-client";

const http = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PATCH: vi.fn(),
  DELETE: vi.fn(),
}));
const access = vi.hoisted(() => ({ can: vi.fn(() => true) }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspace/ws_test",
    organization: { id: "org_test" },
    can: access.can,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));

const collections: Record<string, unknown[]> = {
  "/api/v1/metrics-data-sources": [
    {
      id: "mds_local",
      name: "Local Cache",
      enabled: true,
      builtin: true,
      config: { collection: "proxy" },
    },
  ],
  "/api/v1/environment-providers": [
    { id: "eprov_docker", name: "Docker host", type: "docker", enabled: true },
  ],
  "/api/v1/environment-templates": [
    {
      id: "envtpl_python",
      name: "Python",
      description: null,
      enabled: true,
      version: 2,
    },
    {
      id: "envtpl_retired",
      name: "Retired",
      description: null,
      enabled: false,
      version: 1,
    },
  ],
};

beforeEach(() => {
  access.can.mockReturnValue(true);
  http.DELETE.mockReset().mockResolvedValue({ data: {} });
  http.PATCH.mockReset().mockResolvedValue({ data: {} });
  http.GET.mockImplementation(async (path: string) => ({
    data:
      path === "/api/v1/metrics-data-sources/capabilities"
        ? { proxy: true, native: true, pull: false, collectors: [] }
        : { items: collections[path] ?? [], next_cursor: null },
  }));
  http.POST.mockReset().mockResolvedValue({ data: { id: "env_test" } });
});

async function openCreate() {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <Page title="Environment instances">
          <EnvironmentInstances />
        </Page>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await screen.findByText("No environments yet");
  expect(
    screen.getByRole("link", { name: "Manage providers" }).getAttribute("href"),
  ).toBe("/workspace/ws_test/settings/providers?category=environments");
  await user.click(screen.getByRole("button", { name: "Create environment" }));
  return { cache, user };
}

it("keeps provider navigation beside an empty template collection", async () => {
  http.GET.mockResolvedValue({ data: { items: [], next_cursor: null } });
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <EnvironmentsPage section="templates" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findByText("No environment templates");
  const create = screen.getByRole("link", { name: "Create template" });
  expect(create.getAttribute("href")).toBe(
    "/workspace/ws_test/environments/new",
  );
  expect(create.closest("header")).toBeNull();
  const manage = screen.getByRole("link", { name: "Manage providers" });
  expect(manage.closest("header")).not.toBeNull();
  expect(manage.getAttribute("href")).toBe(
    "/workspace/ws_test/settings/providers?category=environments",
  );
  cache.clear();
});

it.each([null, "mds_local"])(
  "allocates a managed environment with monitoring selection %s",
  async (sourceId) => {
    const { cache, user } = await openCreate();
    await user.type(screen.getByRole("textbox", { name: "Name" }), "Scratch");
    await user.click(screen.getByRole("combobox", { name: "Template" }));
    const python = await screen.findByRole("option", { name: /Python/ });
    expect(screen.queryByRole("option", { name: /Retired/ })).toBeNull();
    await user.click(python);
    if (sourceId) {
      await user.click(
        screen.getByRole("combobox", { name: "Metrics data source" }),
      );
      await user.click(
        await screen.findByRole("option", { name: "Local Cache" }),
      );
    }
    await user.click(
      screen.getByRole("button", { name: "Create environment" }),
    );
    await waitFor(() => expect(http.POST).toHaveBeenCalledOnce());
    expect(http.POST.mock.calls[0]).toEqual([
      "/api/v1/environments",
      {
        body: {
          template_id: "envtpl_python",
          name: "Scratch",
          metrics_data_source_id: sourceId,
        },
      },
    ]);
    cache.clear();
  },
);

it("submits volume mounts selected for an E2B instance", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data:
      path === "/api/v1/environment-providers/{provider_id}"
        ? { type: "e2b" }
        : {
            items:
              path === "/api/v1/environment-templates"
                ? [
                    {
                      id: "envtpl_e2b",
                      name: "E2B sandbox",
                      enabled: true,
                      provider_id: "eprov_e2b",
                      config: {
                        recipe: {
                          volume_mounts: { "/data": "template-volume" },
                        },
                      },
                    },
                  ]
                : (collections[path] ?? []),
            next_cursor: null,
          },
  }));
  const { cache, user } = await openCreate();
  await user.click(screen.getByRole("combobox", { name: "Template" }));
  await user.click(await screen.findByRole("option", { name: /E2B sandbox/ }));
  const volume = await screen.findByDisplayValue("template-volume");
  await user.clear(volume);
  await user.type(volume, "project-a");
  await user.click(screen.getByRole("button", { name: "Create environment" }));
  await waitFor(() =>
    expect(http.POST).toHaveBeenCalledWith("/api/v1/environments", {
      body: {
        template_id: "envtpl_e2b",
        metrics_data_source_id: null,
        recipe_overrides: { volume_mounts: { "/data": "project-a" } },
      },
    }),
  );
  cache.clear();
});

it.each([
  {
    type: "boxd",
    nameKey: "disk_id",
    editKey: "disk_id",
    original: "disk-one",
    next: "disk-two",
  },
  {
    type: "daytona",
    nameKey: "volume_id",
    editKey: "subpath",
    original: "work/one",
    next: "work/two",
  },
  {
    type: "modal",
    nameKey: "volume_name",
    editKey: "sub_path",
    original: "/work/one",
    next: "/work/two",
  },
])(
  "replaces the $type template volume mount for just this instance",
  async ({ type, nameKey, editKey, original, next }) => {
    const mount = {
      [nameKey]: "shared",
      mount_path: "/data",
      [editKey]: original,
    };
    const schema = {
      properties: {
        volumes: { type: "array", items: { $ref: "#/$defs/Mount" } },
      },
      $defs: {
        Mount: {
          type: "object",
          properties: {
            [nameKey]: { type: "string" },
            mount_path: { type: "string" },
            [editKey]: { type: "string" },
          },
        },
      },
    };
    http.GET.mockImplementation(async (path: string) => {
      if (path === "/api/v1/environment-providers/{provider_id}")
        return { data: { type } };
      const items =
        path === "/api/v1/provider-types/{kind}"
          ? [
              {
                type,
                display_name: type,
                environment_schema: schema,
              },
            ]
          : path === "/api/v1/environment-templates"
            ? [
                {
                  id: "envtpl_d",
                  name: "Mounted sandbox",
                  provider_id: "eprov_d",
                  enabled: true,
                  config: { recipe: { volumes: [mount] } },
                },
              ]
            : (collections[path] ?? []);
      return { data: { items, next_cursor: null } };
    });
    const { cache, user } = await openCreate();
    await user.click(screen.getByRole("combobox", { name: "Template" }));
    await user.click(
      await screen.findByRole("option", { name: /Mounted sandbox/ }),
    );
    const input = await screen.findByDisplayValue(original);
    await user.clear(input);
    await user.type(input, next);
    await user.click(
      screen.getByRole("button", { name: "Create environment" }),
    );
    await waitFor(() =>
      expect(http.POST).toHaveBeenCalledWith("/api/v1/environments", {
        body: {
          template_id: "envtpl_d",
          metrics_data_source_id: null,
          recipe_overrides: { volumes: [{ ...mount, [editKey]: next }] },
        },
      }),
    );
    cache.clear();
  },
);

async function openInlineCreate() {
  const get = http.GET.getMockImplementation()!;
  http.GET.mockImplementation((path, options) =>
    path === "/api/v1/provider-types/{kind}"
      ? Promise.resolve({
          data: {
            items: [
              {
                type: "docker",
                display_name: "Docker",
                supports_stop: true,
                supports_destroy: true,
                environment_schema: { type: "object", properties: {} },
              },
            ],
          },
        })
      : get(path, options),
  );
  const result = await openCreate();
  await result.user.click(
    screen.getByRole("button", { name: "Configure directly" }),
  );
  await result.user.click(
    await screen.findByRole("button", { name: "Docker" }),
  );
  await result.user.type(
    screen.getByRole("textbox", { name: "Name" }),
    "Inline sandbox",
  );
  return result;
}

it("creates a managed instance directly with no template by default", async () => {
  const { cache, user } = await openInlineCreate();
  expect(
    screen
      .getByRole("switch", { name: "Save as template" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  expect(screen.queryByText("Template configuration (JSON)")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Create environment" }));
  await waitFor(() => expect(http.POST).toHaveBeenCalledOnce());
  expect(http.POST).toHaveBeenCalledWith("/api/v1/environments", {
    body: {
      name: "Inline sandbox",
      provider_id: "eprov_docker",
      recipe: {},
      metrics_data_source_id: null,
      idle_policy: { stop_after_seconds: 1800, delete_after_seconds: null },
    },
  });
  cache.clear();
});

it.each([true, false])(
  "preserves an inline environment when a template save fails (known refusal: %s)",
  async (known) => {
    const { cache, user } = await openInlineCreate();
    const environment = {
      ...listedEnvironment,
      template_id: null,
      name: "Inline sandbox",
      idle_policy: { stop_after_seconds: 1800, delete_after_seconds: null },
    };
    let rejectTemplate: (error: Error) => void;
    const pendingTemplate = new Promise<never>((_resolve, reject) => {
      rejectTemplate = reject;
    });
    let created = false;
    const get = http.GET.getMockImplementation()!;
    http.GET.mockImplementation((path, options) =>
      path === "/api/v1/environments" && created
        ? Promise.resolve({ data: { items: [environment], next_cursor: null } })
        : get(path, options),
    );
    http.POST.mockImplementationOnce(async () => {
      created = true;
      return { data: environment };
    }).mockImplementationOnce(() => pendingTemplate);
    await user.click(screen.getByRole("switch", { name: "Save as template" }));
    await user.type(
      screen.getByRole("textbox", { name: "Template name" }),
      "Original name",
    );
    await user.click(
      screen.getByRole("button", { name: "Create environment" }),
    );
    await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(
        cache.getQueriesData({ queryKey: ["environments"] })[0]?.[1],
      ).toMatchObject({ items: [environment] }),
    );
    expect(
      screen
        .getByRole("button", { name: "From template" })
        .getAttribute("aria-disabled"),
    ).toBe("true");
    await user.keyboard("{Escape}");
    expect(
      screen.getByRole("dialog", { name: "Create environment" }),
    ).toBeTruthy();
    rejectTemplate!(
      known
        ? new ApiError(
            422,
            "invalid_argument",
            "Template was rejected",
            {},
            null,
          )
        : new Error("Connection was lost"),
    );
    if (known) {
      await screen.findByText(/You can retry saving the template/);
      const name = screen.getByRole("textbox", { name: "Template name" });
      await user.clear(name);
      await user.type(name, "Reusable copy");
      await user.click(
        screen.getByRole("button", { name: "Retry saving template" }),
      );
      await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(3));
      expect(http.POST).toHaveBeenLastCalledWith(
        "/api/v1/environment-templates",
        { body: expect.objectContaining({ name: "Reusable copy" }) },
      );
    } else {
      expect(await screen.findByText(/Check the Templates list/)).toBeTruthy();
      expect(
        screen.queryByRole("button", { name: "Retry saving template" }),
      ).toBeNull();
      await user.click(
        screen.getByRole("button", { name: "View environment" }),
      );
    }
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Create environment" }),
      ).toBeNull(),
    );
    expect(
      http.POST.mock.calls.filter(([path]) => path === "/api/v1/environments"),
    ).toHaveLength(1);
    cache.clear();
  },
);

it("registers an external target by its endpoint and token, with no provider to pick", async () => {
  const { cache, user } = await openCreate();
  await user.click(
    screen.getByRole("button", { name: "External environment" }),
  );
  expect(screen.queryByRole("combobox", { name: "Provider" })).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Template" })).toBeNull();
  await user.type(
    screen.getByLabelText("Endpoint URL"),
    " https://laptop.example.com:8443 ",
  );
  const token = screen.getByLabelText("Token") as HTMLInputElement;
  expect(token.type).toBe("password");
  await user.type(token, "daemon-token");
  await user.click(screen.getByRole("button", { name: "Create environment" }));
  await waitFor(() => expect(http.POST).toHaveBeenCalledOnce());
  expect(http.POST.mock.calls[0]).toEqual([
    "/api/v1/environments",
    expect.objectContaining({
      body: {
        endpoint: "https://laptop.example.com:8443",
        token: "daemon-token",
        metrics_data_source_id: null,
      },
    }),
  ]);
  cache.clear();
});

it("distinguishes lost and permanently unavailable targets from ready instances", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data: {
      items:
        path === "/api/v1/environments"
          ? [
              {
                id: "env_lost",
                name: "Lost sandbox",
                status: "ready",
                failure: { code: "environment_lost", permanent: true },
              },
              {
                id: "env_unavailable",
                name: "Unavailable sandbox",
                status: "ready",
                failure: { code: "provider_invalid", permanent: true },
              },
              {
                id: "env_ready",
                name: "Healthy sandbox",
                status: "ready",
                failure: null,
              },
              {
                id: "env_retrying",
                name: "Retrying sandbox",
                status: "ready",
                failure: {
                  code: "provider_credential_changed",
                  permanent: false,
                },
              },
            ]
          : (collections[path] ?? []),
      next_cursor: null,
    },
  }));
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <Page title="Environment instances">
          <EnvironmentInstances />
        </Page>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findByText("Lost sandbox");
  expect(screen.getByText("Environment lost")).toBeTruthy();
  expect(screen.getByText("Environment unavailable")).toBeTruthy();
  expect(screen.getAllByText("state.ready")).toHaveLength(2);
  cache.clear();
});

const listedEnvironment = {
  id: "env_test",
  workspace_id: "ws_test",
  name: "Scratch sandbox",
  kind: "managed",
  template_id: "envtpl_python" as string | null,
  provider_id: "eprov_docker",
  status: "ready",
  version: 3,
  failure: null,
  updated_at: "2026-11-17T00:00:00Z",
  desktop_preview: "not_configured",
};

function openInstances({
  writable = true,
  detailFails = false,
  seedStaleDetail = true,
  environment = listedEnvironment,
} = {}) {
  access.can.mockImplementation(() => writable);
  const initialRead = http.GET.getMockImplementation()!;
  http.GET.mockImplementation(async (path: string, ...args: unknown[]) => {
    if (path === "/api/v1/environments")
      return { data: { items: [environment], next_cursor: null } };
    if (path === "/api/v1/environments/{environment_id}") {
      if (detailFails) throw new Error("Environment read failed");
      return {
        data: environment,
        response: new Response(null, { headers: { ETag: '"env_test:3"' } }),
      };
    }
    if (path === "/api/v1/environment-templates/{template_id}")
      return {
        data: {
          name: "Python",
          config: { stop_after_seconds: 1200, delete_after_seconds: null },
        },
      };
    if (path === "/api/v1/environment-providers/{provider_id}")
      return { data: { type: "docker", name: "Docker host" } };
    if (path === "/api/v1/provider-types/{kind}")
      return {
        data: {
          items: [
            { type: "docker", supports_stop: true, supports_destroy: true },
          ],
        },
      };
    return initialRead(path, ...args);
  });
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 15_000 } },
  });
  if (seedStaleDetail)
    cache.setQueryData(["environment", listedEnvironment.id], {
      value: { ...environment, version: 1 },
      etag: '"env_test:1"',
    });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <EnvironmentInstances />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { cache, user: userEvent.setup() };
}

it("deletes from the row menu only after confirmation, uses the current ETag and preserves failures", async () => {
  const { cache, user } = openInstances();
  await screen.findByText("Scratch sandbox");
  expect(
    http.GET.mock.calls.some(
      ([path]) => path === "/api/v1/environments/{environment_id}",
    ),
  ).toBe(false);
  await user.click(screen.getByRole("button", { name: "Environment actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  const dialog = await screen.findByRole("dialog", {
    name: "Delete environment",
  });
  expect(within(dialog).getByText("Scratch sandbox")).toBeTruthy();
  expect(screen.queryByText("Effective retention policy")).toBeNull();
  expect(http.DELETE).not.toHaveBeenCalled();
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Delete environment" }),
    ).toBeNull(),
  );
  expect(http.DELETE).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Environment actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  http.DELETE.mockRejectedValueOnce(new Error("Environment is in use"));
  await user.click(screen.getByRole("button", { name: "Delete environment" }));
  expect(await screen.findByText("Environment is in use")).toBeTruthy();
  expect(http.DELETE).toHaveBeenCalledWith(
    "/api/v1/environments/{environment_id}",
    {
      params: { path: { environment_id: "env_test" } },
      headers: { "If-Match": '"env_test:3"' },
    },
  );
  http.GET.mockClear();
  await user.click(screen.getByRole("button", { name: "Delete environment" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Delete environment" }),
    ).toBeNull(),
  );
  expect(
    http.GET.mock.calls.some(([path]) => path === "/api/v1/environments"),
  ).toBe(true);
  cache.clear();
});

it.each([
  ["read-only access", { writable: false, detailFails: false }],
  ["a failed current-state read", { writable: true, detailFails: true }],
])(
  "keeps details accessible without lifecycle actions for %s",
  async (_name, options) => {
    const { cache, user } = openInstances(options);
    await user.click(
      await screen.findByRole("button", { name: "Environment actions" }),
    );
    expect(
      await screen.findByRole("menuitem", { name: "Details" }),
    ).toBeTruthy();
    if (options.detailFails) await screen.findByText("Environment read failed");
    expect(screen.queryByRole("menuitem", { name: "Stop" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Delete" })).toBeNull();
    if (options.writable === false) {
      expect(
        http.GET.mock.calls.some(
          ([path]) => path === "/api/v1/environments/{environment_id}",
        ),
      ).toBe(false);
      await user.click(screen.getByRole("menuitem", { name: "Details" }));
      await screen.findByText("Effective retention policy");
    }
    cache.clear();
  },
);

it("starts a stopped inline instance with the current ETag", async () => {
  const { cache, user } = openInstances({
    environment: { ...listedEnvironment, template_id: null, status: "stopped" },
  });
  await screen.findByText("Custom environment");
  await user.click(screen.getByRole("button", { name: "Environment actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Start" }));
  await user.click(
    within(
      await screen.findByRole("dialog", { name: "Start environment" }),
    ).getByRole("button", { name: "Start environment" }),
  );
  await waitFor(() =>
    expect(http.POST).toHaveBeenCalledWith(
      "/api/v1/environments/{environment_id}/start",
      {
        params: { path: { environment_id: "env_test" } },
        headers: { "If-Match": '"env_test:3"' },
      },
    ),
  );
  cache.clear();
});

it("resets an idle override to live template inheritance", async () => {
  const environment = {
    ...listedEnvironment,
    idle_policy: { stop_after_seconds: null, delete_after_seconds: null },
  };
  const { cache, user } = openInstances({
    environment,
    seedStaleDetail: false,
  });
  await user.click(await screen.findByText("Scratch sandbox"));
  const reset = await screen.findByRole("button", {
    name: "Reset to template",
  });
  http.PATCH.mockImplementationOnce(async () => {
    Object.assign(environment, { idle_policy: null });
    return { data: environment };
  });
  await user.click(reset);
  await screen.findByText("Inherits from template");
  expect(http.PATCH).toHaveBeenCalledWith(
    "/api/v1/environments/{environment_id}",
    {
      params: { path: { environment_id: "env_test" } },
      headers: { "If-Match": '"env_test:3"' },
      body: { idle_policy: null },
    },
  );
  expect(screen.getByRole("button", { name: "Customize" })).toBeTruthy();
  cache.clear();
});

it("requests App-owned instances and shows attribution in the row", async () => {
  const env = {
    id: "env_review",
    name: "Research sandbox",
    template_id: "envtpl_python",
    provider_id: "eprov_docker",
    app_id: "review.app",
    status: "ready",
    updated_at: "2026-11-25T12:00:00Z",
  };
  const setupGet = http.GET.getMockImplementation()!;
  http.GET.mockImplementation((path, options) =>
    path === "/api/v1/environments"
      ? Promise.resolve({ data: { items: [env], next_cursor: null } })
      : setupGet(path, options),
  );
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={[`/environments?app_id=${env.app_id}`]}>
        <EnvironmentInstances />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(
    (await screen.findByRole("row", { name: /Research sandbox/ })).textContent,
  ).toContain(env.app_id);
  expect(http.GET).toHaveBeenCalledWith(
    "/api/v1/environments",
    expect.objectContaining({
      params: { query: expect.objectContaining({ app_id: env.app_id }) },
    }),
  );
});
