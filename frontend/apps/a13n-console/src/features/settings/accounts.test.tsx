// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AccountConnections } from "./account-connections";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ServiceAccounts } from "./accounts";
import { ApiKeys } from "./keys";

const http = vi.hoisted(() => ({ GET: vi.fn(), PUT: vi.fn() }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_design" },
    basePath: "/workspace/design",
    can: () => true,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { defaultValue?: string }) =>
      options?.defaultValue ?? key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("describes each service account in its row", async () => {
  http.GET.mockResolvedValue({
    data: {
      items: [
        {
          id: "sa_deploy",
          name: "Deploy bot",
          description: "Publishes releases from CI.",
          role: "runner",
          status: "active",
          organization_id: "org_acme",
          workspace_id: "ws_design",
          version: 1,
          created_at: "2026-09-01T00:00:00Z",
          updated_at: "2026-09-01T00:00:00Z",
        },
      ],
      next_cursor: null,
    },
    response: new Response(),
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <ServiceAccounts />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText("Deploy bot")).toBeTruthy();
  expect(screen.getByText("Publishes releases from CI.")).toBeTruthy();
});

it("offers key creation only in the empty state for a service account", async () => {
  http.GET.mockResolvedValue({
    data: { items: [], next_cursor: null },
    response: new Response(),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ApiKeys accountId="sa_deploy" actions="inline" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const empty = (await screen.findByText("No API keys")).closest<HTMLElement>(
    '[data-slot="empty"]',
  )!;
  expect(screen.getAllByRole("button", { name: "Create key" })).toEqual([
    within(empty).getByRole("button", { name: "Create key" }),
  ]);
});

it("grants and revokes one connection without changing other connections", async () => {
  const user = userEvent.setup();
  let granted = false;
  const response = (data: unknown) => ({ data, response: new Response() });
  http.GET.mockImplementation(async () =>
    response({
      items: [
        {
          connection_id: "conn_figma",
          created_at: "2026-12-02T10:00:00Z",
          name: "Figma",
          access: granted ? "all" : "none",
        },
        {
          connection_id: "conn_other",
          name: "Figma",
          created_at: "2026-12-01T10:00:00Z",
          access: "limited",
        },
      ],
      next_cursor: null,
    }),
  );
  http.PUT.mockImplementation(async (_, options) => {
    granted = options.body.allowed;
    return response({
      connection_id: "conn_figma",
      name: "Figma",
      access: granted ? "all" : "none",
    });
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AccountConnections accountId="sa_studio" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const box = await screen.findByRole("checkbox", { name: "Figma conn_figma" });
  const legacy = screen.getByRole("checkbox", { name: "Figma conn_other" });
  expect(http.GET.mock.calls[0][1].params.query.ready_only).toBe(true);
  for (const id of ["conn_figma", "conn_other"]) {
    expect(
      screen
        .getByRole("link", { name: `Connection details · Figma · ${id}` })
        .getAttribute("href"),
    ).toBe(`/workspace/design/connections?connection=${id}`);
  }
  expect(legacy.getAttribute("aria-checked")).toBe("true");
  for (const allowed of [true, false]) {
    await user.click(box);
    await waitFor(() =>
      expect(box.getAttribute("aria-checked")).toBe(String(allowed)),
    );
    expect(http.PUT).toHaveBeenLastCalledWith(
      "/api/v1/workspaces/{workspace_id}/service-accounts/{account_id}/connections/{connection_id}",
      {
        params: {
          path: {
            workspace_id: "ws_design",
            account_id: "sa_studio",
            connection_id: "conn_figma",
          },
        },
        body: { allowed },
      },
    );
    expect(legacy.getAttribute("aria-checked")).toBe("true");
  }
});
