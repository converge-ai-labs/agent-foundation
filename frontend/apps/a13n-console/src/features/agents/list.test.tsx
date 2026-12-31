import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { Agents } from "./list";

const http = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspace/test",
    can: () => false,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(values?.[name] ?? name)),
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const agent = (name: string, archived = false) => ({
  id: `ap_${name.toLowerCase()}`,
  name,
  description: "",
  source: "custom",
  image_url: null,
  default_revision_id: null,
  archived_at: archived ? "2026-09-20T00:00:00Z" : null,
  updated_at: "2026-09-20T00:00:00Z",
});

function renderAgents() {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <Agents />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return cache;
}

it("adds archived agents and searches on the Service, from the first page", async () => {
  http.GET.mockImplementation(async (_path: string, options) => {
    const { archived, q, cursor } = options.params.query;
    const items =
      archived === undefined
        ? [agent("First"), agent("Retired", true)]
        : q
          ? q === "scout"
            ? [agent("Scout")]
            : []
          : cursor
            ? [agent("Second")]
            : [agent("First")];
    return {
      data: {
        items,
        next_cursor: archived === undefined || q || cursor ? null : "two",
      },
      response: new Response(),
    };
  });
  renderAgents();
  const user = userEvent.setup();
  await screen.findByRole("link", { name: /First/ });
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByRole("link", { name: /Second/ });
  await user.click(screen.getByRole("button", { name: "Archived" }));
  await screen.findByRole("link", { name: /Retired/ });
  expect(http.GET).toHaveBeenLastCalledWith(
    "/api/v1/agents",
    expect.objectContaining({
      params: {
        query: { limit: 30, cursor: undefined },
      },
    }),
  );
  await user.click(screen.getByRole("button", { name: "Archived" }));
  await user.type(screen.getByRole("searchbox"), "Scout");
  await screen.findByRole("link", { name: /Scout/ });
  expect(http.GET).toHaveBeenLastCalledWith(
    "/api/v1/agents",
    expect.objectContaining({
      params: {
        query: { limit: 30, cursor: undefined, archived: false, q: "scout" },
      },
    }),
  );
  await user.type(screen.getByRole("searchbox"), "s");
  await screen.findByText("No matching agents");
  await user.click(screen.getByRole("button", { name: "Clear" }));
  await waitFor(() =>
    expect(screen.getByRole("link", { name: /First/ })).toBeTruthy(),
  );
});

it("queries only assigned revisions and shows each model on its own row", async () => {
  const items = [
    agent("Draft"),
    { ...agent("First"), default_revision_id: "rev_1" },
    agent("Another draft"),
    { ...agent("Second"), default_revision_id: "rev_2" },
  ];
  const revisions = vi.fn(async ({ agent_id }: { agent_id: string }) => ({
    config: { model: `${agent_id}_model` },
  }));
  http.GET.mockImplementation(async (path: string, options) => ({
    data: path.endsWith("/revisions/{revision_id}")
      ? await revisions(options.params.path)
      : { items: path === "/api/v1/agents" ? items : [], next_cursor: null },
    response: new Response(),
  }));

  const cache = renderAgents();
  const first = await screen.findByRole("row", { name: /First/ });
  const second = screen.getByRole("row", { name: /Second/ });
  expect(await within(first).findByText("ap_first_model")).toBeTruthy();
  expect(await within(second).findByText("ap_second_model")).toBeTruthy();
  expect(screen.getAllByRole("cell", { name: "—" })).toHaveLength(2);
  expect(revisions.mock.calls).toEqual([
    [{ agent_id: "ap_first", revision_id: "rev_1" }],
    [{ agent_id: "ap_second", revision_id: "rev_2" }],
  ]);
  expect(
    cache.getQueryCache().findAll({ queryKey: ["agent-revision"] }),
  ).toHaveLength(2);
});
