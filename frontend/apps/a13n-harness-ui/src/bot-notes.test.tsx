// @vitest-environment jsdom
import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ThreadBotNote } from "./bot-notes";
import { ConversationDetails } from "./conversations/details";
import { createTransport } from "./transport/client";
import { TransportContext } from "./transport/context";

vi.mock("./bot", () => ({
  useBot: () => ({ data: { enabled: true, state: { paused: true } } }),
}));
vi.mock("./conversations/message-text", () => ({
  MessageText: ({ text }: { text: string }) => <div>{text}</div>,
}));
let queries: QueryClient;
let transport: ReturnType<typeof createTransport>;
afterEach(() => {
  cleanup();
  queries.clear();
  transport.close();
  vi.unstubAllGlobals();
});
function mount(view: React.ReactNode) {
  const requests: string[] = [];
  let content = "Full handoff with verified references.";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      requests.push(`${request.method} ${path}`);
      if (path === "/api/bot/notes")
        return Response.json({
          notes: content
            ? [
                {
                  thread_id: "thread-work",
                  title: "Checkout reliability",
                  project_id: "project-atlas",
                  summary: "Short handoff.",
                  updated_at: "2026-11-12T01:00:00Z",
                  archived: false,
                },
              ]
            : [],
          next_offset: null,
        });
      if (path === "/api/bot/notes/thread-work")
        return Response.json({ thread_id: "thread-work", content });
      if (path === "/api/threads/activity") return Response.json({ rows: [] });
      if (path === "/api/threads/thread-work")
        return Response.json({
          thread: {
            thread_id: "thread-work",
            configuration: { agent_source: { kind: "agent" } },
          },
        });
      if (path === "/api/threads/thread-work/children")
        return Response.json({ executions: [], total: 0 });
      if (path === "/api/threads/thread-work/work")
        return Response.json({
          tasks: { page: { tasks: [] } },
          notes: {
            page: {
              notes: [{ key: "Private note", value: "Work in progress" }],
            },
          },
        });
      if (path === "/api/projects")
        return Response.json([
          { project_id: "project-atlas", name: "Atlas", roots: [] },
        ]);
      return Response.json({});
    }),
  );
  queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  transport = createTransport("test-only-key", () => {});
  render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={transport}>
        <MemoryRouter>{view}</MemoryRouter>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );
  return {
    requests,
    clear: () => {
      content = "";
    },
  };
}

it("keeps the own Bot Note separate from private notes and shows paused follow-up", async () => {
  const fixture = mount(<ThreadBotNote threadId="thread-work" />);
  expect(await screen.findByRole("heading", { name: "Bot Note" })).toBeTruthy();
  expect(screen.getByText("Automation paused")).toBeTruthy();
  expect(
    await screen.findByText("Full handoff with verified references."),
  ).toBeTruthy();
  expect(
    screen.getByText(
      "Shared handoff with Bot, separate from this chat's private working notes.",
    ),
  ).toBeTruthy();
  fixture.clear();
  act(() => {
    void queries.invalidateQueries({ queryKey: ["bot-note", "thread-work"] });
  });
  expect(await screen.findByText("No Bot Note.")).toBeTruthy();
  expect(fixture.requests.every((request) => request.startsWith("GET "))).toBe(
    true,
  );
});

it("shows the Bot Note from Tasks & usage without opening a private note", async () => {
  mount(<ConversationDetails threadId="thread-work" reconcile={vi.fn()} />);
  await userEvent.click(screen.getByRole("tab", { name: "Tasks & usage" }));
  const panel = within(screen.getByRole("tabpanel", { name: "Tasks & usage" }));
  const privateNote = await panel.findByText("Private note");
  const botNote = await panel.findByRole("heading", { name: "Bot Note" });
  expect(privateNote.closest("details")?.open).toBe(false);
  expect(botNote.closest("section")?.parentElement).toBe(
    privateNote.closest("section"),
  );
  expect(
    await panel.findByText("Full handoff with verified references."),
  ).toBeTruthy();
});

it("does not query or show the Bot Note in read-only chat details", async () => {
  const { requests } = mount(
    <ConversationDetails threadId="thread-work" reconcile={vi.fn()} readOnly />,
  );
  await userEvent.click(screen.getByRole("tab", { name: "Tasks & usage" }));
  expect(await screen.findByText("Private note")).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Bot Note" })).toBeNull();
  expect(requests).not.toContain("GET /api/bot/notes/thread-work");
});
