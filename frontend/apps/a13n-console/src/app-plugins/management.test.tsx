// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import "../i18n";
import { providerDiscoveryKey } from "../features/providers/discovery";
import { AppManagement } from "./management";

const data = vi.hoisted(() => ({
  inventory: {
    id: "org_one",
    version: 1,
    permissions: ["admin"],
    items: [
      {
        app_id: "test.providers",
        enabled: true,
        name: "App Providers",
        distribution: "test-providers",
        version: "1",
        provider_types: [{ kind: "browser", type: "test_browser" }],
      },
    ],
  },
  PUT: vi.fn(),
}));
vi.mock("../auth/context", () => ({
  useClient: () => ({ http: { PUT: data.PUT } }),
}));
vi.mock("../layout/workspace", () => ({
  useAccess: () => ({
    organization: { id: "org_one" },
    organizationCan: () => true,
    workspaces: [{ id: "ws_one" }],
  }),
}));
vi.mock("./registry", () => ({
  catalogKey: (id: string) => ["app-plugins", id],
  useAppCatalog: () => ({ data: data.inventory }),
  useAppPlugins: () => ({ apps: [] }),
}));

it("cancels and invalidates organization-scoped discovery and existing resource reads after a policy change", async () => {
  const cache = new QueryClient();
  const discover = [
    ...providerDiscoveryKey("org_one"),
    "ws_one",
    "types",
    "browser",
  ];
  const other = [
    ...providerDiscoveryKey("org_two"),
    "ws_two",
    "types",
    "browser",
  ];
  const provider = ["browser-providers", "ws_one", "detail", "bprov_one"];
  for (const key of [discover, other, provider])
    cache.setQueryData(key, { items: [] });
  const cancel = vi.spyOn(cache, "cancelQueries");
  const changed = {
    ...data.inventory,
    version: 2,
    items: [{ ...data.inventory.items[0], enabled: false }],
  };
  data.PUT.mockResolvedValue({ data: changed });
  render(
    <QueryClientProvider client={cache}>
      <AppManagement />
    </QueryClientProvider>,
  );
  expect(screen.getByText("browser:test_browser")).toBeTruthy();
  await userEvent.click(screen.getByRole("switch", { name: "App Providers" }));
  await waitFor(() =>
    expect(cache.getQueryState(discover)?.isInvalidated).toBe(true),
  );
  expect(cancel).toHaveBeenCalledWith({
    queryKey: providerDiscoveryKey("org_one"),
  });
  expect(cache.getQueryState(provider)?.isInvalidated).toBe(true);
  expect(cache.getQueryState(other)?.isInvalidated).toBe(false);
  expect(cache.getQueryData(["app-plugins", "org_one"])).toEqual(changed);
  cache.clear();
});
