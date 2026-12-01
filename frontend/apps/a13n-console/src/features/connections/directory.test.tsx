import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { NewConnection } from "./new";

const http = vi.hoisted(() => ({ GET: vi.fn() }));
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

const app = (key: string, name = key) => ({
  key,
  name,
  description: "Code hosting",
  logo_url: null,
  authentication_methods: ["OAUTH2"],
});
const page = (items: unknown[], next_cursor: string | null = null) => ({
  items,
  next_cursor,
});
const provider = {
  id: "cprov_test",
  type: "composio",
  name: "Composio",
  enabled: true,
  credential_configured: true,
  config: {},
  version: 1,
};
const appPath = "/api/v1/connector-providers/{provider_id}/apps";
const mcpPath = "/api/v1/mcp-servers";
const detailPath = "/api/v1/connector-providers/{provider_id}/apps/{app}";
function respond(path: string) {
  if (path === "/api/v1/connector-providers") return page([provider]);
  if (path === "/api/v1/provider-types/{kind}")
    return page([
      {
        type: "composio",
        authentication: { mode: "required" },
        configuration_schema: {},
      },
    ]);
  if (path === mcpPath)
    return page([
      {
        key: "remote",
        name: "Remote example",
        url: "https://example.com/mcp",
        description: "MCP example",
        authentication: { mode: "none" },
      },
    ]);
  if (path === detailPath)
    return {
      ...app("github", "GitHub"),
      setup_schema: { type: "object", properties: {} },
      unavailable_reason: null,
    };
  return page([]);
}
async function open() {
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <NewConnection onConnected={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "New connection" }));
  return user;
}
const success = (data: unknown) => ({ data, response: new Response() });
afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it("loads at the provider boundary, retains rows on failure, and searches without reusing the cursor", async () => {
  let intersect: (() => void) | undefined;
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(private callback: IntersectionObserverCallback) {}
      observe(target: Element) {
        if (target.textContent?.includes("Load more applications"))
          intersect = () =>
            this.callback(
              [{ isIntersecting: true, target } as IntersectionObserverEntry],
              this as unknown as IntersectionObserver,
            );
      }
      disconnect() {}
      unobserve() {}
    },
  );
  let failNext = true;
  http.GET.mockImplementation(async (path, options) => {
    if (path !== appPath) return success(respond(path));
    const query = options.params.query;
    if (query.query) return success(page([app("github", "GitHub")]));
    if (query.cursor) {
      if (failNext) throw new Error("Next page failed");
      return success(page([app("gitlab", "GitLab")]));
    }
    return success(page([app("github", "GitHub")], "page2"));
  });
  const user = await open();
  const group = await screen.findByRole("group", { name: "Composio" });
  await within(group).findByRole("button", { name: /GitHub/ });
  await screen.findByRole("button", { name: /Remote example/ });
  expect(
    http.GET.mock.calls.filter(([path]) => path === detailPath),
  ).toHaveLength(0);
  const mcpCalls = http.GET.mock.calls.filter(
    ([path]) => path === mcpPath,
  ).length;
  await waitFor(() => expect(intersect).toBeDefined());
  act(() => intersect!());
  await within(group).findByText("Next page failed");
  expect(within(group).getByRole("button", { name: /GitHub/ })).toBeTruthy();
  expect(http.GET.mock.calls.filter(([path]) => path === mcpPath)).toHaveLength(
    mcpCalls,
  );
  failNext = false;
  await user.click(within(group).getByRole("button", { name: "Reload" }));
  await within(group).findByRole("button", { name: /GitLab/ });
  await user.type(screen.getByRole("searchbox"), "github");
  await waitFor(() =>
    expect(
      http.GET.mock.calls.some(
        ([path, options]) =>
          path === appPath &&
          options.params.query.query === "github" &&
          options.params.query.cursor === undefined,
      ),
    ).toBe(true),
  );
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: /GitLab/ })).toBeNull(),
  );
  await user.click(screen.getByRole("button", { name: /GitHub/ }));
  await waitFor(() =>
    expect(http.GET.mock.calls.some(([path]) => path === detailPath)).toBe(
      true,
    ),
  );
});

it("refreshes one provider from its first page and preserves visible rows while waiting", async () => {
  let release: ((value: unknown) => void) | undefined;
  http.GET.mockImplementation(async (path, options) => {
    if (path !== appPath) return success(respond(path));
    if (options.params.query.refresh)
      return new Promise((resolve) => {
        release = resolve;
      });
    return success(page([app("github", "GitHub")]));
  });
  const user = await open();
  const group = await screen.findByRole("group", { name: "Composio" });
  await within(group).findByRole("button", { name: /GitHub/ });
  const mcpCalls = http.GET.mock.calls.filter(
    ([path]) => path === mcpPath,
  ).length;
  await user.click(
    within(group).getByRole("button", { name: "Refresh applications" }),
  );
  expect(within(group).getByRole("button", { name: /GitHub/ })).toBeTruthy();
  await waitFor(() => expect(release).toBeDefined());
  act(() => release!(success(page([app("gitlab", "GitLab")]))));
  await within(group).findByRole("button", { name: /GitLab/ });
  expect(within(group).queryByRole("button", { name: /GitHub/ })).toBeNull();
  expect(http.GET.mock.calls.filter(([path]) => path === mcpPath)).toHaveLength(
    mcpCalls,
  );
});
