// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TooltipProvider } from "a13n-ui";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../../service-client";
import type { AgentConfig } from "./configuration";
import { AgentToolsets } from "./toolsets";

const http = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspace/ws_test",
    organization: { id: "org_test" },
    can: () => true,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(values?.[name] ?? name)),
  }),
}));
const web = {
  key: "web",
  display_name: "Web",
  description: "Web tools from the service catalogue.",
  default_enabled: false,
  config_schema: {},
  tools: ["search", "scrape", "fetch", "download"].map((key) => ({
    key,
    display_name: `Display ${key}`,
    description: `Catalogue description for ${key}`,
    execution_id: key,
    model_name: key,
    default_enabled: false,
    default_permission: "allow",
    supported_permissions: ["inherit", "allow", "ask", "deny", "review"],
    config_schema: {},
    resource_selector: ["search", "scrape"].includes(key)
      ? { kind: "web_provider", operation: key }
      : null,
  })),
};
const initial: NonNullable<AgentConfig["toolsets"]> = {
  web: {
    enabled: false,
    tools: {
      search: { enabled: false, permission: "ask", config: { max_results: 7 } },
      scrape: { enabled: false, permission: "review", config: {} },
    },
  },
};

function renderDraft(
  starting: NonNullable<AgentConfig["toolsets"]>,
  onRequireReviewer = vi.fn(),
  onReview = vi.fn(),
  readOnly = false,
) {
  function Draft() {
    const [value, setValue] = useState(starting);
    return (
      <>
        <AgentToolsets
          value={value}
          onChange={setValue}
          config={{
            model: "model-test",
            toolsets: value,
          }}
          agentId="ap_test"
          readOnly={readOnly}
          onRequireReviewer={onRequireReviewer}
          onReview={onReview}
        />
        <output data-testid="draft">{JSON.stringify(value)}</output>
      </>
    );
  }
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      {/* These assertions cover help content, not the hover delay. */}
      <TooltipProvider delay={0}>
        <Draft />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return {
    user: userEvent.setup(),
    draft: () => JSON.parse(screen.getByTestId("draft").textContent!),
  };
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.resetAllMocks();
});

it("renders catalogue labels and descriptions while keeping model-facing tool names", async () => {
  const group = {
    ...web,
    key: "catalog_extension",
    display_name: "Catalogue extension",
    tools: [
      { ...web.tools[0], resource_selector: null },
      { ...web.tools[1], resource_selector: null, description: "" },
    ],
  };
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [group] }
      : { items: [], next_cursor: null },
  }));
  const { user } = renderDraft({});
  const title = await screen.findByText("Catalogue extension");
  expect(
    screen.getByRole("checkbox", { name: "Enable Catalogue extension tools" }),
  ).toBeTruthy();
  expect(screen.getByText(group.description)).toBeTruthy();
  await user.click(title.closest("button")!);
  expect(screen.getByRole("checkbox", { name: "search" })).toBeTruthy();
  expect(screen.getByText("Catalogue description for search")).toBeTruthy();
  expect(screen.queryByText("Display search")).toBeNull();
  expect(screen.getByRole("checkbox", { name: "scrape" })).toBeTruthy();
  expect(screen.getByText("Display scrape")).toBeTruthy();
});

it("keeps disabled child settings, edits permissions, and validates the candidate without saving", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : { items: [], next_cursor: null },
  }));
  http.POST.mockResolvedValue({
    response: new Response(null, { status: 204 }),
  });
  const { user, draft } = renderDraft(initial);
  await screen.findByText("Off");
  expect(screen.getByRole("heading", { name: "Tools" })).toBeTruthy();
  await user.click(screen.getByText("Web").closest("button")!);
  expect(screen.getByText("search")).toBeTruthy();
  expect(screen.queryByText("Display search")).toBeNull();
  expect(
    screen
      .getByRole("checkbox", { name: "search" })
      .hasAttribute("data-disabled"),
  ).toBe(true);
  expect(
    screen
      .getByRole("checkbox", { name: "scrape" })
      .hasAttribute("data-disabled"),
  ).toBe(true);
  expect(
    screen
      .getByRole("checkbox", { name: "fetch" })
      .hasAttribute("data-disabled"),
  ).toBe(true);
  expect(
    document.getElementById(
      screen
        .getByRole("checkbox", { name: "search" })
        .getAttribute("aria-describedby")!,
    )?.textContent,
  ).toBe("Add an eligible Host backend to enable this tool.");
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  expect(screen.getByText("Backends")).toBeTruthy();
  expect(
    screen
      .getByRole("combobox", { name: "Add backend" })
      .hasAttribute("data-disabled"),
  ).toBe(true);
  await user.hover(
    screen.getByRole("button", { name: "Include domains help" }),
  );
  expect(
    await screen.findByText(
      /Only listed domains and their subdomains are allowed/,
    ),
  ).toBeTruthy();
  const fetchPermissions = screen.getByRole("group", {
    name: "fetch permission",
  });
  expect(
    within(fetchPermissions)
      .getByRole("button", { name: "Allow" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  expect(
    within(fetchPermissions).queryByRole("button", { name: /inherit/i }),
  ).toBeNull();
  expect(
    within(fetchPermissions).getByRole("button", { name: "Auto review" }),
  ).toBeTruthy();
  expect(screen.getByText("This tool uses automatic review.")).toBeTruthy();
  await user.hover(
    within(fetchPermissions).getByRole("button", { name: "Allow" }),
  );
  expect(
    await screen.findByText("Run without asking for approval."),
  ).toBeTruthy();
  expect(draft().web.tools.search.config.max_results).toBe(7);
  expect(draft().web.tools.scrape.permission).toBe("review");
  const permissions = screen.getByRole("group", { name: "search permission" });
  expect(
    within(permissions)
      .getByRole("button", { name: "Ask" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  await user.click(within(permissions).getByRole("button", { name: "Allow" }));
  expect(draft().web.tools.search.config.max_results).toBe(7);
  expect(draft().web.tools.search.permission).toBe("allow");
  await user.click(screen.getByRole("checkbox", { name: "Enable Web tools" }));
  expect(draft().web.tools.search.config.max_results).toBe(7);
  expect(
    ["fetch", "download"].every((tool) => draft().web.tools[tool].enabled),
  ).toBe(true);
  expect(draft().web.tools.search.config.backends).toEqual(["native"]);
  expect(draft().web.tools.scrape.enabled).toBe(false);
  await user.click(screen.getByRole("checkbox", { name: "Enable Web tools" }));
  expect(
    Object.values(draft().web.tools).every(
      (tool) => !(tool as { enabled: boolean }).enabled,
    ),
  ).toBe(true);
  expect(draft().web.tools.search.config.max_results).toBe(7);
  await waitFor(() =>
    expect(http.POST).toHaveBeenCalledWith(
      "/api/v1/agents/validate",
      expect.objectContaining({
        body: {
          config: {
            model: "model-test",
            toolsets: draft(),
          },
          agent_id: "ap_test",
        },
      }),
    ),
  );
  expect(screen.queryByRole("alert")).toBeNull();
});

it("links to model settings for a structured model refusal", async () => {
  http.GET.mockResolvedValue({ data: { items: [web], next_cursor: null } });
  http.POST.mockRejectedValue(
    new ApiError(
      400,
      "invalid_argument",
      "Unknown model",
      {
        fields: [{ field: "body.config.model", reason: "not_found" }],
      },
      null,
    ),
  );
  renderDraft(initial);
  expect(
    await screen.findByRole("link", { name: "Manage models" }),
  ).toBeTruthy();
});

it("places a draft refusal under the affected Web operation", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : { items: [], next_cursor: null },
  }));
  const field = "toolsets.web.tools.search.config.backends";
  http.POST.mockRejectedValue(
    new ApiError(
      400,
      "invalid_argument",
      `${field}: web_provider wp_missing not found`,
      {
        fields: [
          { field: "name", reason: "string_type" },
          { field, reason: "web_provider wp_missing not found" },
        ],
      },
      null,
    ),
  );
  const { user } = renderDraft(initial);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain(
    "Display search: web_provider wp_missing not found",
  );
  await user.click((await screen.findByText("Web")).closest("button")!);
  const search = screen
    .getByRole("button", { name: "Configure search" })
    .closest('[data-slot="collapsible"]')!;
  expect(within(search as HTMLElement).getByRole("alert").textContent).toBe(
    "web_provider wp_missing not found",
  );
  expect(http.POST).toHaveBeenCalledOnce();
});

it("defaults to the first compatible Web Provider and shows its logo in the selector", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : path.endsWith("/provider-types/{kind}")
        ? {
            items: [
              {
                type: "brave",
                operations: ["search"],
                authentication: { mode: "required" },
                configuration_schema: {},
              },
              {
                type: "exa",
                operations: ["search", "scrape"],
                authentication: { mode: "required" },
                configuration_schema: {},
              },
            ],
          }
        : path.endsWith("/web-providers")
          ? {
              items: [
                {
                  id: "wprov_brave",
                  name: "Brave account",
                  type: "brave",
                  workspace_id: "ws_test",
                  enabled: true,
                  credential_configured: true,
                },
                {
                  id: "wprov_exa",
                  name: "Exa account",
                  type: "exa",
                  workspace_id: "ws_test",
                  enabled: true,
                  credential_configured: true,
                },
              ],
              next_cursor: null,
            }
          : { items: [], next_cursor: null },
  }));
  const { user, draft } = renderDraft(initial);
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  await user.click(screen.getByRole("checkbox", { name: "Enable Web tools" }));
  expect(draft().web.tools.search.config.backends).toEqual(["wprov_brave"]);
  expect(draft().web.tools.scrape.config.backends).toEqual(["wprov_exa"]);
  const selector = screen.getByRole("combobox", { name: "Add backend" });
  await user.click(selector);
  const exa = await screen.findByRole("option", { name: /Exa account/ });
  expect(exa.querySelector("img")?.getAttribute("src")).toContain(
    "exa-color.svg",
  );
  await user.click(exa);
  await user.click(screen.getByRole("button", { name: "Move Exa account up" }));
  expect(draft().web.tools.search.config.backends).toEqual([
    "wprov_exa",
    "wprov_brave",
  ]);
  expect(screen.getByRole("list").textContent).toMatch(
    /Exa account.*Brave account/,
  );
  expect(
    screen
      .getByRole("checkbox", { name: "Native" })
      .getAttribute("aria-checked"),
  ).toBe("false");
});

it("shows only effective child access when a group is off and bulk toggles its children", async () => {
  const assets = {
    key: "assets",
    display_name: "Assets",
    default_enabled: false,
    config_schema: {},
    tools: [
      {
        key: "publish",
        display_name: "Publish",
        execution_id: "publish",
        model_name: "publish_asset",
        default_enabled: true,
        default_permission: "allow",
        supported_permissions: ["allow", "ask", "deny"],
        config_schema: {},
        resource_selector: null,
      },
    ],
  };
  const starting: NonNullable<AgentConfig["toolsets"]> = {
    assets: {
      enabled: false,
      tools: { publish: { enabled: true, permission: "ask" } },
    },
  };
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [assets] }
      : { items: [], next_cursor: null },
  }));
  const { user, draft } = renderDraft(starting);
  await user.click((await screen.findByText("Assets")).closest("button")!);
  const group = screen.getByRole("checkbox", { name: "Enable Assets tools" });
  const child = screen.getByRole("checkbox", { name: "publish_asset" });
  expect(group.getAttribute("aria-checked")).toBe("false");
  expect(child.getAttribute("aria-checked")).toBe("false");
  expect(child.hasAttribute("data-disabled")).toBe(true);
  expect(draft().assets.tools.publish.enabled).toBe(true);
  await user.click(group);
  expect(child.getAttribute("aria-checked")).toBe("true");
  expect(child.hasAttribute("data-disabled")).toBe(false);
  await user.click(group);
  expect(child.getAttribute("aria-checked")).toBe("false");
  expect(draft().assets.tools.publish.enabled).toBe(false);
});

it("does not replace an unavailable saved Web Provider when enabling the group", async () => {
  const starting: NonNullable<AgentConfig["toolsets"]> = {
    web: {
      enabled: false,
      tools: {
        search: {
          enabled: true,
          permission: "allow",
          config: { provider_id: "wprov_removed" },
        },
      },
    },
  };
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : path.endsWith("/provider-types/{kind}")
        ? {
            items: [
              {
                type: "brave",
                operations: ["search"],
                authentication: { mode: "required" },
                configuration_schema: {},
              },
            ],
          }
        : {
            items: [
              {
                id: "wprov_brave",
                name: "Brave",
                type: "brave",
                workspace_id: "ws_test",
                enabled: true,
                credential_configured: true,
              },
            ],
            next_cursor: null,
          },
  }));
  const { user, draft } = renderDraft(starting);
  await user.click((await screen.findByText("Web")).closest("button")!);
  const group = screen.getByRole("checkbox", { name: "Enable Web tools" });
  await waitFor(() => expect(group.hasAttribute("data-disabled")).toBe(false));
  await user.click(group);
  const search = screen.getByRole("checkbox", { name: "search" });
  expect(search.getAttribute("aria-checked")).toBe("true");
  expect(search.hasAttribute("data-disabled")).toBe(false);
  expect(screen.getByText("4 of 4 on")).toBeTruthy();
  expect(draft().web.tools.search.config.provider_id).toBe("wprov_removed");
  expect(draft().web.tools.search.enabled).toBe(true);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  expect(
    screen.getByText("Provider is not in the workspace catalog."),
  ).toBeTruthy();
  expect(draft().web.tools.search.config.provider_id).toBe("wprov_removed");
});

it("keeps an enabled tool checked while its backend list is empty", async () => {
  const starting: NonNullable<AgentConfig["toolsets"]> = {
    web: {
      enabled: true,
      tools: { search: { enabled: true, config: {} } },
    },
  };
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : path.endsWith("/provider-types/{kind}")
        ? {
            items: [
              {
                type: "brave",
                operations: ["search"],
                authentication: { mode: "required" },
                configuration_schema: {},
              },
            ],
          }
        : {
            items: [
              {
                id: "wprov_brave",
                name: "Brave",
                type: "brave",
                workspace_id: "ws_test",
                enabled: true,
                credential_configured: true,
              },
            ],
            next_cursor: null,
          },
  }));
  const { user, draft } = renderDraft(starting);
  await user.click((await screen.findByText("Web")).closest("button")!);
  const search = screen.getByRole("checkbox", { name: "search" });
  await waitFor(() => expect(search.hasAttribute("data-disabled")).toBe(false));
  expect(search.getAttribute("aria-checked")).toBe("true");
  expect(screen.getByText("1 of 4 on")).toBeTruthy();
  await user.click(search);
  expect(draft().web.tools.search).toMatchObject({
    enabled: false,
    config: { backends: [] },
  });
  await user.click(search);
  expect(draft().web.tools.search).toMatchObject({
    enabled: true,
    config: { backends: ["native"] },
  });
});

it("enables local Web tools while Provider discovery is still pending", async () => {
  let finishProviders!: (value: unknown) => void;
  const pendingProviders = new Promise((resolve) => {
    finishProviders = resolve;
  });
  http.GET.mockImplementation((path: string) => {
    if (path.endsWith("/web-providers")) return pendingProviders;
    return Promise.resolve({
      data: path.endsWith("/toolsets")
        ? { items: [web] }
        : {
            items: [
              {
                type: "brave",
                operations: ["search"],
                authentication: { mode: "required" },
                configuration_schema: {},
              },
            ],
          },
    });
  });
  const { user, draft } = renderDraft(initial);
  await user.click((await screen.findByText("Web")).closest("button")!);
  const group = screen.getByRole("checkbox", { name: "Enable Web tools" });
  await user.click(group);
  expect(group.getAttribute("aria-checked")).toBe("true");
  expect(draft().web.tools.fetch.enabled).toBe(true);
  expect(draft().web.tools.download.enabled).toBe(true);
  expect(draft().web.tools.search.enabled).toBe(false);
  finishProviders({
    data: {
      items: [
        {
          id: "wprov_brave",
          name: "Brave",
          type: "brave",
          workspace_id: "ws_test",
          enabled: true,
          credential_configured: true,
        },
      ],
      next_cursor: null,
    },
  });
  const search = screen.getByRole("checkbox", { name: "search" });
  await waitFor(() => expect(search.hasAttribute("data-disabled")).toBe(false));
  await user.click(search);
  expect(draft().web.tools.search.config.backends).toEqual(["wprov_brave"]);
});

it("selects platform tools one by one, with writes asking by default", async () => {
  const tool = (key: string, display_name: string, permission: string) => ({
    ...web.tools[2],
    key,
    display_name,
    description: "",
    execution_id: `mcp/platform/${key}`,
    model_name: key,
    default_enabled: true,
    default_permission: permission,
  });
  const execution = {
    key: "execution",
    display_name: "Execution",
    description: "Sessions, threads, runs, traces and findings.",
    default_enabled: false,
    platform: true,
    config_schema: {},
    tools: [
      tool("get_trace", "GET /traces/{trace_id}", "allow"),
      tool("create_finding", "POST /findings", "ask"),
    ],
  };
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web, execution] }
      : { items: [], next_cursor: null },
  }));
  http.POST.mockResolvedValue({
    response: new Response(null, { status: 204 }),
  });
  const { user, draft } = renderDraft({
    execution: {
      enabled: false,
      tools: {
        get_trace: { enabled: true, permission: "inherit" },
        create_finding: { enabled: true, permission: "inherit" },
      },
    },
  });
  // Platform groups stay out of the main list, under the advanced section.
  expect(await screen.findByText("Web")).toBeTruthy();
  expect(screen.queryByText("Execution")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Platform tools" }));
  await user.click(
    screen.getByRole("checkbox", { name: "Enable Execution tools" }),
  );
  await user.click(screen.getByText("Execution").closest("button")!);
  await user.click(screen.getByRole("checkbox", { name: "get_trace" }));
  expect(draft().execution.enabled).toBe(true);
  expect(draft().execution.tools.get_trace.enabled).toBe(false);
  // An inherited permission shows the tool's default: a write asks.
  const writes = screen.getByRole("group", {
    name: "create_finding permission",
  });
  expect(
    within(writes)
      .getByRole("button", { name: "Ask" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  await user.click(within(writes).getByRole("button", { name: "Allow" }));
  expect(draft().execution.tools.create_finding).toEqual({
    enabled: true,
    permission: "allow",
  });
});

it("selects automatic review and opens a rule for the catalogue execution identity", async () => {
  const onRequireReviewer = vi.fn(),
    onReview = vi.fn();
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? {
          items: [
            { ...web, tools: [{ ...web.tools[2], execution_id: "web.fetch" }] },
          ],
        }
      : { items: [], next_cursor: null },
  }));
  http.POST.mockResolvedValue({
    response: new Response(null, { status: 204 }),
  });
  const { user, draft } = renderDraft({}, onRequireReviewer, onReview);
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Auto review" }));
  expect(draft().web.tools.fetch.permission).toBe("review");
  expect(onRequireReviewer).toHaveBeenCalledOnce();
  await user.click(screen.getByRole("button", { name: "Tool review rule" }));
  expect(onReview).toHaveBeenCalledWith({
    selector: "web.fetch",
    label: "fetch",
  });
});

it("leaves Web activation to the operation checkbox and clears the last native option", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : { items: [], next_cursor: null },
  }));
  const { user, draft } = renderDraft({
    web: {
      enabled: true,
      tools: {
        search: {
          enabled: false,
          permission: "allow",
          config: {
            backends: ["native"],
            native: { external_web_access: false },
          },
        },
        scrape: {
          enabled: true,
          permission: "ask",
          config: { backends: ["wprov_host"] },
        },
      },
    },
  });
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  await user.click(screen.getByText("Native options"));
  await user.click(screen.getByRole("checkbox", { name: "Live web access" }));
  expect(draft().web.tools.search).toMatchObject({
    enabled: false,
    config: { backends: ["native"] },
  });
  expect(draft().web.tools.search.config).not.toHaveProperty("native");
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  await user.click(screen.getByRole("button", { name: "Configure scrape" }));
  expect(
    screen
      .getByRole("checkbox", { name: "Native" })
      .hasAttribute("data-disabled"),
  ).toBe(true);
  await user.click(screen.getByRole("button", { name: "Remove wprov_host" }));
  expect(draft().web.tools.scrape).toMatchObject({
    enabled: true,
    config: { backends: [] },
  });
  expect(
    screen
      .getByRole("checkbox", { name: "scrape" })
      .getAttribute("aria-checked"),
  ).toBe("true");
});

const legacy = "Legacy account";
const provider = (id: string, name: string, type: string, extra = {}) => ({
  id,
  name,
  type,
  workspace_id: "ws_test",
  enabled: true,
  credential_configured: true,
  ...extra,
});
const webAccounts = [
  provider("old", legacy, "exa", { enabled: false }),
  provider("deepseek", "DeepSeek Web", "deepseek"),
  provider("fallback", "Exa fallback", "exa"),
  provider("brave", "Search only", "brave"),
  provider("missing", "No key account", "exa", {
    credential_configured: false,
  }),
  provider("unknown", "Unknown provider", "unknown"),
];
const webTypes = [
  { type: "brave", operations: ["search"] },
  {
    type: "deepseek",
    operations: ["search", "scrape"],
    supports_restricted_scrape: false,
  },
  {
    type: "exa",
    operations: ["search", "scrape"],
    supports_restricted_scrape: true,
  },
].map((item) => ({
  ...item,
  authentication: { mode: "required" },
  configuration_schema: {},
}));

function switchCatalog() {
  http.GET.mockImplementation(async (path: string) => ({
    data: path.endsWith("/toolsets")
      ? { items: [web] }
      : path.endsWith("/provider-types/{kind}")
        ? { items: webTypes }
        : { items: webAccounts, next_cursor: null },
  }));
}

function switchDraft(target: "search" | "scrape") {
  return {
    web: {
      enabled: true,
      tools: {
        search: {
          enabled: true,
          permission: "allow",
          config: {
            backends:
              target === "search" ? ["native", "old", "fallback"] : ["brave"],
            ...(target === "search" && {
              native: { search_context_size: "high" },
            }),
            max_results: 7,
          },
        },
        scrape: {
          enabled: true,
          permission: "ask",
          config: {
            backends: target === "scrape" ? ["fallback", "old"] : ["fallback"],
            max_content_bytes: 300000,
          },
        },
        fetch: { enabled: false, permission: "deny", config: {} },
      },
    },
  } satisfies NonNullable<AgentConfig["toolsets"]>;
}

it.each(["search", "scrape"] as const)(
  "places a disabled %s backend refusal on its row and validates the repaired route",
  async (target) => {
    switchCatalog();
    const field = `toolsets.web.tools.${target}.config.backends.1`;
    const reason = "web_provider old is disabled";
    http.POST.mockImplementation(async (_, { body }) => {
      if (
        body.config.toolsets.web.tools[target].config.backends.includes("old")
      ) {
        throw new ApiError(
          400,
          "invalid_argument",
          `${field}: ${reason}`,
          { fields: [{ field, reason }] },
          null,
        );
      }
      return { response: { status: 204 } };
    });
    const start = switchDraft(target);
    const { user, draft } = renderDraft(start);
    await user.click((await screen.findByText("Web")).closest("button")!);
    await user.click(
      screen.getByRole("button", { name: `Configure ${target}` }),
    );
    const remove = await screen.findByRole("button", {
      name: `Remove ${legacy}`,
    });
    const row = remove.closest("li")!;
    expect(within(row).getByText(legacy)).toBeTruthy();
    const status = await within(row).findByRole("alert");
    expect(status.textContent).toBe("Disabled");
    expect(status.getAttribute("data-slot")).toBe("badge");
    await user.click(remove);
    const add = screen.getByRole("combobox", { name: "Add backend" });
    await user.click(add);
    await user.click(
      await screen.findByRole("option", { name: "DeepSeek Web · Workspace" }),
    );
    const expected = structuredClone(start);
    expected.web.tools[target].config.backends.splice(1, 1);
    expected.web.tools[target].config.backends.push("deepseek");
    expect(draft()).toEqual(expected);
    await waitFor(() =>
      expect(http.POST).toHaveBeenLastCalledWith(
        "/api/v1/agents/validate",
        expect.objectContaining({
          body: {
            config: { model: "model-test", toolsets: expected },
            agent_id: "ap_test",
          },
        }),
      ),
    );
    expect(screen.queryByRole("alert")).toBeNull();
  },
);

it("explains why selected and candidate backends cannot serve restricted Scrape", async () => {
  switchCatalog();
  const start: NonNullable<AgentConfig["toolsets"]> = switchDraft("scrape");
  start.web!.tools!.scrape!.config = {
    ...start.web!.tools!.scrape!.config,
    backends: ["deepseek"],
    allow_domains: ["example.com"],
  };
  const { user } = renderDraft(start);
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure scrape" }));
  const row = (
    await screen.findByRole("button", { name: "Remove DeepSeek Web" })
  ).closest("li")!;
  expect(within(row).getByText("DeepSeek Web")).toBeTruthy();
  expect(within(row).getByText("Restricted scrape not supported")).toBeTruthy();
  expect(
    screen.getByText("Domain restrictions require a Host backend."),
  ).toBeTruthy();
  const add = screen.getByRole("combobox", { name: "Add backend" });
  await user.click(add);
  for (const name of [
    "Search only · Workspace Scrape not supported",
    "No key account · Workspace Missing credentials",
    `${legacy} · Workspace Disabled`,
    "Unknown provider · Workspace Provider type is not in the catalog.",
  ]) {
    expect(
      (await screen.findByRole("option", { name })).getAttribute(
        "aria-disabled",
      ),
    ).toBe("true");
  }
  const exa = await screen.findByRole("option", {
    name: "Exa fallback · Workspace",
  });
  expect(exa.getAttribute("aria-disabled")).not.toBe("true");
});

it("keeps saved choices on catalog failure and offers a catalog retry", async () => {
  switchCatalog();
  const get = http.GET.getMockImplementation()!;
  http.GET.mockImplementation((path, options) =>
    path.endsWith("/provider-types/{kind}")
      ? Promise.reject(new Error("Metadata fetch failed"))
      : get(path, options),
  );
  const { user, draft } = renderDraft(switchDraft("search"));
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  expect(await screen.findByText("Could not load Web Providers.")).toBeTruthy();
  expect(
    screen
      .getByRole("combobox", { name: "Add backend" })
      .hasAttribute("data-disabled"),
  ).toBe(true);
  expect(
    screen.queryByText("Provider is not in the workspace catalog."),
  ).toBeNull();
  expect(draft().web.tools.search.config.backends).toEqual([
    "native",
    "old",
    "fallback",
  ]);
  http.GET.mockImplementation(get);
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await waitFor(() =>
    expect(
      screen
        .getByRole("combobox", { name: "Add backend" })
        .hasAttribute("data-disabled"),
    ).toBe(false),
  );
});

it.each(["request", "field"])(
  "ignores a stale %s failure while the new draft is debouncing",
  async (kind) => {
    switchCatalog();
    let rejectOld!: (error: Error) => void;
    http.POST.mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          rejectOld = reject;
        }),
    );
    const { user } = renderDraft(switchDraft("scrape"));
    await user.click((await screen.findByText("Web")).closest("button")!);
    await user.click(screen.getByRole("button", { name: "Configure scrape" }));
    await waitFor(() => expect(http.POST).toHaveBeenCalledOnce());
    const oldSignal = http.POST.mock.calls[0]![1].signal;
    await user.click(screen.getByRole("button", { name: `Remove ${legacy}` }));
    expect(oldSignal.aborted).toBe(true);
    expect(http.POST).toHaveBeenCalledOnce();
    const field = "toolsets.web.tools.scrape.config.backends.1";
    await act(async () =>
      rejectOld(
        kind === "field"
          ? new ApiError(
              400,
              "invalid_argument",
              "Outdated refusal",
              { fields: [{ field, reason: "disabled" }] },
              null,
            )
          : new Error("Outdated network error"),
      ),
    );
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("alert")).toBeNull();
  },
);

function webRefusal(field: string, reason: string) {
  return new ApiError(
    400,
    "invalid_argument",
    `${field}: ${reason}`,
    { fields: [{ field, reason }] },
    null,
  );
}

it("shows an unavailable saved provider without editing controls or validation in read-only mode", async () => {
  switchCatalog();
  const { user } = renderDraft(
    switchDraft("search"),
    undefined,
    undefined,
    true,
  );
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  const row = (await screen.findByText("Disabled", { exact: true })).closest(
    "li",
  )!;
  expect(within(row).getByText(legacy)).toBeTruthy();
  expect(within(row).queryByRole("button")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Add backend" })).toBeNull();
  expect(http.POST).not.toHaveBeenCalled();
});

it.each([
  [
    "absent",
    "web_provider absent not found",
    "Provider is not in the workspace catalog.",
  ],
  [
    "unknown",
    "Provider type web:unknown is not available",
    "Provider type is not in the catalog.",
  ],
])(
  "announces the catalog explanation only once for an unavailable %s row",
  async (id, reason, description) => {
    switchCatalog();
    http.POST.mockRejectedValue(
      webRefusal("toolsets.web.tools.search.config.backends.0", reason),
    );
    const start = switchDraft("search");
    start.web.tools.search.config.backends = [id];
    const { user } = renderDraft(start);
    await user.click((await screen.findByText("Web")).closest("button")!);
    await user.click(screen.getByRole("button", { name: "Configure search" }));
    const alert = await screen.findByRole("alert");
    expect(alert.closest("li")).toBeTruthy();
    expect(alert.textContent).toBe(description);
    expect(screen.queryByText(reason)).toBeNull();
  },
);

it("does not announce a second error for a native-only route that requires a Host backend", async () => {
  switchCatalog();
  const start = switchDraft("search");
  Object.assign(start.web.tools.search.config, {
    backends: ["native"],
    allow_domains: ["example.com"],
  });
  const reason = "search needs a Host backend";
  http.POST.mockRejectedValue(
    webRefusal("toolsets.web.tools.search.config.backends", reason),
  );
  const { user } = renderDraft(start);
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  expect(
    screen.getByText("Domain restrictions require a Host backend."),
  ).toBeTruthy();
  await screen.findByText(reason);
  expect(screen.getAllByRole("alert").map((node) => node.textContent)).toEqual([
    reason,
  ]);
});

it("keeps a search refusal out of an extension toolset with the same tool key", async () => {
  switchCatalog();
  const get = http.GET.getMockImplementation()!;
  const extension = {
    ...web,
    key: "extension",
    display_name: "Extension",
    tools: [{ ...web.tools[0], resource_selector: null }],
  };
  http.GET.mockImplementation((path, options) =>
    path.endsWith("/toolsets")
      ? Promise.resolve({ data: { items: [web, extension] } })
      : get(path, options),
  );
  const reason = "Search needs a backend";
  http.POST.mockRejectedValue(
    webRefusal("toolsets.web.tools.search.config.backends", reason),
  );
  const { user } = renderDraft(switchDraft("search"));
  const group = (await screen.findByText("Extension")).closest("button")!;
  await user.click(group);
  await screen.findByRole("alert");
  expect(within(group.closest("section")!).queryByRole("alert")).toBeNull();
});

it("debounces A → B → A from scratch and reloads a transient validation failure", async () => {
  switchCatalog();
  const reason = "check this route";
  http.POST.mockRejectedValueOnce(
    webRefusal("toolsets.web.tools.search.config.backends", reason),
  )
    .mockRejectedValueOnce(
      new ApiError(503, "unavailable", "Temporarily unavailable", {}, null),
    )
    .mockResolvedValue({ response: { status: 204 } });
  const start = switchDraft("search");
  const { user } = renderDraft(start);
  await user.click((await screen.findByText("Web")).closest("button")!);
  await user.click(screen.getByRole("button", { name: "Configure search" }));
  await screen.findByText(reason);
  const max = screen.getByRole("spinbutton", { name: "Maximum results" });
  const advance = (ms: number) =>
    act(async () => vi.advanceTimersByTimeAsync(ms));
  vi.useFakeTimers();
  fireEvent.change(max, { target: { value: "8" } });
  await advance(100);
  fireEvent.change(max, { target: { value: "7" } });
  expect(screen.queryByRole("alert")).toBeNull();
  await advance(349);
  expect(http.POST).toHaveBeenCalledOnce();
  await advance(1);
  expect(http.POST).toHaveBeenCalledTimes(2);
  await advance(10);
  const retry = screen.getByRole("button", { name: "Reload" });
  fireEvent.click(retry);
  await advance(10);
  expect(http.POST).toHaveBeenCalledTimes(3);
  expect(http.POST.mock.calls[2]![1].body.config.toolsets).toEqual(start);
  expect(screen.queryByRole("alert")).toBeNull();
});
