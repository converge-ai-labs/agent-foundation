import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, it, vi } from "vitest";
import type { Schema } from "../../../../shared/api";
import { fixtureRun } from "../fixture";
import { RunDetailsDialog } from "./run-details";

const get = vi.hoisted(() => vi.fn());
vi.mock("../../../../auth/context", () => ({
  useClient: () => ({ workspace: () => ({ GET: get }) }),
}));
vi.mock("../../../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_1" },
    basePath: "/workspace/ws_1",
    can: () => false,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));

it.each<{
  configuration?: Schema["RunView"]["options"]["configuration"];
  visible: string[];
}>([
  { visible: ["Unrestricted"] },
  {
    configuration: { allowed_hosts: null, extensions: {} },
    visible: ["Unrestricted"],
  },
  { configuration: { allowed_hosts: [] }, visible: ["Deny all"] },
  {
    configuration: {
      allowed_hosts: ["example.com", "regex:host[0-9]{1,3}", "2001:db8::1"],
      extensions: {
        "example.routing": { enabled: true },
        "example.flag": false,
      },
    },
    visible: ["example.com", "regex:host[0-9]{1,3}", "2001:db8::1"],
  },
])(
  "displays the accepted host policy ($visible) and any extensions",
  async ({ configuration, visible }) => {
    const run = fixtureRun({ options: configuration ? { configuration } : {} });
    get.mockImplementation(async (path: string) => ({
      response: new Response(),
      data:
        path === "/api/v1/runs/{run_id}"
          ? run
          : path.endsWith("/usage")
            ? { models: [] }
            : path.includes("/agents/")
              ? { id: run.agent_id, name: "Researcher" }
              : { items: [], next_cursor: null },
    }));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <RunDetailsDialog run={run} index={null} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Details" }));
    const section = await screen.findByRole("button", {
      name: "Run configuration",
    });
    expect(section.getAttribute("aria-expanded")).toBe("false");
    await user.click(section);
    const hosts = screen.getByRole("group", { name: "Allowed hosts" });
    for (const label of visible)
      expect(within(hosts).getByText(label)).toBeTruthy();
    expect(hosts.textContent).toContain(
      "They do not isolate DNS or IP traffic.",
    );
    if (configuration?.extensions?.["example.routing"]) {
      expect(screen.getByRole("heading", { name: "Extensions" })).toBeTruthy();
      expect(
        screen.getByRole("group", { name: "example.routing" }).textContent,
      ).toContain('"enabled": true');
      expect(
        screen.getByRole("group", { name: "example.flag" }).textContent,
      ).toContain("false");
    } else {
      expect(screen.queryByRole("heading", { name: "Extensions" })).toBeNull();
    }
  },
);

it("lists the captured browser order and the default", async () => {
  const run = fixtureRun({
    browser_bindings: [
      { browser_id: "browser_default", tab_access: "thread" },
      { browser_id: "browser_secondary", tab_access: "global" },
    ],
  });
  get.mockImplementation(async (path: string) => ({
    response: new Response(),
    data:
      path === "/api/v1/runs/{run_id}"
        ? run
        : path.endsWith("/usage")
          ? { models: [] }
          : { items: [], next_cursor: null },
  }));
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <RunDetailsDialog run={run} index={1} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "Details" }));
  await userEvent.click(
    await screen.findByRole("button", { name: "Captured browsers" }),
  );
  expect(await screen.findByText("browser_default")).toBeTruthy();
  expect(screen.getByText("browser_secondary")).toBeTruthy();
  expect(screen.getByText("Default")).toBeTruthy();
});
