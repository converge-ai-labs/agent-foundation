// @vitest-environment jsdom
import { i18n } from "../i18n";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TransportContext } from "../transport/context";
import { createTransport } from "../transport/client";
import { ArchivedPage } from "./archived";

const clients: QueryClient[] = [];
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  clients.forEach((client) => client.clear());
  vi.unstubAllGlobals();
});
function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  render(
    <QueryClientProvider client={client}>
      <TransportContext value={createTransport("test", () => {})}>
        <MemoryRouter>
          <ArchivedPage />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
}
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
const row = (id: string, archived = true) => ({
  thread: {
    thread_id: id,
    title: id,
    archived,
    metadata_version: 3,
    configuration: {
      project_id: "project-one",
      agent_source: { kind: "configured", id: "assistant" },
    },
    root_activity: { state: "inactive" },
  },
  project_name: "One",
});

it("renders the server's deletion deadline and keeps protected chats restorable", async () => {
  const deadline = new Date(Date.now() + 7 * 86_400_000).toISOString();
  const eligible = row("Eligible");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      json({
        rows: [
          {
            ...eligible,
            thread: { ...eligible.thread, auto_delete_at: deadline },
          },
          row("Protected"),
        ],
        next_cursor: null,
      }),
    ),
  );
  mount();
  expect(
    (await screen.findByText("Deletes in 7 days")).getAttribute("datetime"),
  ).toBe(deadline);
  expect(screen.getByText("No automatic deletion")).toBeTruthy();
  expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Restore Protected" })
      .disabled,
  ).toBe(false);
});

it("queries only archived chats with independent search and pagination, then restores without navigating", async () => {
  const urls: URL[] = [];
  let restored = false;
  let mutation: unknown;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (request.method === "PATCH") {
        mutation = await request.json();
        restored = true;
        return json({
          ...row("Stored", false).thread,
          metadata_version: 4,
        });
      }
      urls.push(url);
      const searching = !!url.searchParams.get("query");
      return json({
        rows: searching
          ? []
          : url.searchParams.has("cursor")
            ? [row("Older")]
            : restored
              ? []
              : [row("Stored"), row("Active", false)],
        next_cursor:
          !searching && !restored && !url.searchParams.has("cursor")
            ? "older"
            : null,
      });
    }),
  );
  mount();
  await screen.findByRole("link", { name: /Stored.*One/ });
  expect(screen.queryByRole("link", { name: "Active" })).toBeNull();
  expect(urls[0].searchParams.get("archived_only")).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByRole("link", { name: /Older.*One/ });
  expect(urls.at(-1)?.searchParams.get("cursor")).toBe("older");
  fireEvent.click(screen.getByRole("button", { name: "Restore Stored" }));
  await waitFor(() =>
    expect(screen.queryByRole("link", { name: /Stored.*One/ })).toBeNull(),
  );
  expect(mutation).toEqual({ expected_version: 3, patch: { archived: false } });
  expect(screen.getByRole("heading", { name: "Archived chats" })).toBeTruthy();
  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "missing" },
  });
  await screen.findByText("No matching chats");
  expect(urls.at(-1)?.searchParams.has("cursor")).toBe(false);
});
