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

it("expands only the active section at /settings/voice?tab=shortcuts", () => {
  const nav = renderNavigation("/settings/voice?tab=shortcuts");
  const list = nav.getByRole("list", { name: "Chat sections" });
  expect(nav.getAllByRole("list")).toEqual([list]);
  expect(list.previousElementSibling?.textContent).toBe("Chats");
  expect(list.previousElementSibling?.hasAttribute("aria-current")).toBe(false);
  const active = within(list).getByRole("link", {
    name: "Workbench shortcuts",
    current: "page",
  });
  expect(nav.getByRole("link", { current: "page" })).toBe(active);
  expect(active.getAttribute("href")).toBe("/settings/chats?tab=shortcuts");
});

it("keeps the parent link current at /settings/defaults", () => {
  const nav = renderNavigation("/settings/defaults");
  expect(nav.getByRole("link", { current: "page" }).textContent).toBe(
    "Defaults",
  );
  expect(nav.queryByRole("list")).toBeNull();
});
