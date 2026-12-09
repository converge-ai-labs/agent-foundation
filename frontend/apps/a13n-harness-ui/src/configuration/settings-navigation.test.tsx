// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it } from "vitest";
import type { Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { SettingsNavigation } from "./settings-navigation";

function renderNavigation(path: string) {
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  queries.setQueryData(["sources"], { sources: [] });
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: {} } as Transport}>
        <MemoryRouter initialEntries={[path]}>
          <SettingsNavigation backTo="/" updateIndicator={null} />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  return within(screen.getByRole("navigation", { name: "Settings sections" }));
}

afterEach(cleanup);

it.each([
  [
    "/settings/appearance",
    "Preferences",
    "Preference sections",
    "Appearance & profile",
    "/settings",
  ],
  [
    "/settings/notifications",
    "Preferences",
    "Preference sections",
    "Notifications",
    "/settings/notifications",
  ],
  ["/settings/voice", "Chats", "Chat sections", "Voice", "/settings/voice"],
  [
    "/settings/voice?tab=shortcuts",
    "Chats",
    "Chat sections",
    "Workbench shortcuts",
    "/settings/chats?tab=shortcuts",
  ],
  [
    "/settings/agents?tab=policies",
    "Agents",
    "Agent sections",
    "Policies & execution",
    "/settings/agents?tab=policies",
  ],
  [
    "/settings/models?tab=defaults",
    "Models",
    "Model sections",
    "Caching & media",
    "/settings/models?tab=defaults",
  ],
  [
    "/settings/accounts",
    "Accounts & keys",
    "Account settings",
    "Subscription accounts",
    "/settings/accounts",
  ],
  [
    "/settings/accounts?tab=accounts",
    "Accounts & keys",
    "Account settings",
    "Subscription accounts",
    "/settings/accounts",
  ],
  [
    "/settings/accounts?tab=keys",
    "Accounts & keys",
    "Account settings",
    "API keys",
    "/settings/accounts?tab=keys",
  ],
  [
    "/settings/connections?tab=web-providers",
    "Connections",
    "Connection sections",
    "Web providers",
    "/settings/connections?tab=web-providers",
  ],
  [
    "/settings/environments",
    "Environments",
    "Environment sections",
    "Local runtime",
    "/settings/environments?tab=runtime",
  ],
  [
    "/settings/environments?tab=browser",
    "Environments",
    "Environment sections",
    "Host browser",
    "/settings/environments?tab=browser",
  ],
])(
  "expands only the active section at %s",
  (path, parent, section, label, href) => {
    const nav = renderNavigation(path);
    const list = nav.getByRole("list", { name: section });
    expect(nav.getAllByRole("list")).toEqual([list]);
    expect(list.previousElementSibling?.textContent).toBe(parent);
    expect(list.previousElementSibling?.hasAttribute("aria-current")).toBe(
      false,
    );
    const active = within(list).getByRole("link", {
      name: label,
      current: "page",
    });
    expect(nav.getByRole("link", { current: "page" })).toBe(active);
    expect(active.getAttribute("href")).toBe(href);
  },
);

it.each([
  ["/settings/defaults", "Defaults"],
  ["/settings/bot", "Bot"],
  ["/settings/memory", "Memory"],
  ["/settings/apps", "App Plugins"],
  ["/settings/diagnostics", "Health & updates"],
  ["/settings/resources", "Configuration files"],
])("keeps the parent link current at %s", (path, label) => {
  const nav = renderNavigation(path);
  expect(nav.getByRole("link", { current: "page" }).textContent).toBe(label);
  expect(nav.queryByRole("list")).toBeNull();
});
