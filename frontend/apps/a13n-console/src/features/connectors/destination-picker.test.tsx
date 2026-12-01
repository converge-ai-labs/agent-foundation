import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { EventSessionPicker, EventThreadPicker } from "./destination-picker";

const http = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({ workspace: { id: "ws_fixture" } }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (text: string) => text,
    i18n: { resolvedLanguage: "en" },
  }),
}));
const sessionId = "sess_" + "1".repeat(24),
  threadId = "thread_" + "2".repeat(32);
const session = {
  view: "compact",
  id: sessionId,
  workspace_id: "ws_fixture",
  title: "Issue triage",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};
const thread = {
  view: "compact",
  id: threadId,
  workspace_id: "ws_fixture",
  session_id: sessionId,
  created_at: "2026-12-01T00:00:00Z",
};
const response = (items: unknown[], next_cursor: string | null = null) => ({
  data: { items, next_cursor },
  response: new Response(),
});
const cache = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
function mount(kind: "session" | "thread", initial = "") {
  function Form() {
    const [value, setValue] = useState(initial);
    return (
      <>
        <output data-testid="selection">{value}</output>
        {kind === "session" ? (
          <EventSessionPicker value={value} onChange={setValue} />
        ) : (
          <EventThreadPicker value={value} onChange={setValue} />
        )}
      </>
    );
  }
  return render(
    <QueryClientProvider client={cache}>
      <Form />
    </QueryClientProvider>,
  );
}
afterEach(() => {
  cache.clear();
  vi.resetAllMocks();
});

it("loads on open, debounces title search, pages on demand and submits only a selection", async () => {
  const second = {
    ...session,
    id: "sess_" + "3".repeat(24),
    title: "Issue backlog",
  };
  http.GET.mockImplementation(async (_path, options) =>
    options.params.query.cursor
      ? response([second])
      : response([session], "next"),
  );
  mount("session");
  expect(http.GET).not.toHaveBeenCalled();
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Session ID" }));
  await screen.findByRole("option", { name: /Issue triage/ });
  await user.type(
    await screen.findByPlaceholderText("Search sessions by title or ID…"),
    "Issue",
  );
  expect(screen.getByTestId("selection").textContent).toBe("");
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/sessions",
      expect.objectContaining({
        params: {
          query: expect.objectContaining({
            view: "compact",
            event_target: true,
            title: "Issue",
            limit: 20,
          }),
        },
      }),
    ),
  );
  await user.click(await screen.findByRole("button", { name: "Load more" }));
  await user.click(
    await screen.findByRole("option", { name: /Issue backlog/ }),
  );
  expect(screen.getByTestId("selection").textContent).toBe(second.id);
  expect(
    http.GET.mock.calls.filter(
      ([, options]) =>
        options.params.query.title === "Issue" && !options.params.query.cursor,
    ),
  ).toHaveLength(1);
});

it("resolves a pasted Thread ID without browsing a Session, then clears it when changing Session", async () => {
  const other = {
    ...session,
    id: "sess_" + "4".repeat(24),
    title: "Other session",
  };
  http.GET.mockImplementation(async (path, options) =>
    path.endsWith("threads")
      ? response([thread])
      : response(options.params.query.q ? [session] : [session, other]),
  );
  mount("thread");
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Thread ID" }));
  expect(http.GET).not.toHaveBeenCalled();
  await user.type(
    await screen.findByPlaceholderText("Select a thread or paste its ID…"),
    threadId,
  );
  await user.click(
    await screen.findByRole("option", { name: new RegExp(threadId) }),
  );
  expect(screen.getByTestId("selection").textContent).toBe(threadId);
  expect(http.GET).toHaveBeenCalledWith(
    "/api/v1/threads",
    expect.objectContaining({
      params: {
        query: expect.objectContaining({
          q: threadId,
          view: "compact",
          event_target: true,
          session_id: undefined,
        }),
      },
    }),
  );
  await user.click(screen.getByRole("combobox", { name: "Session ID" }));
  await user.click(
    await screen.findByRole("option", { name: /Other session/ }),
  );
  expect(screen.getByTestId("selection").textContent).toBe("");
  await user.click(screen.getByRole("combobox", { name: "Thread ID" }));
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/threads",
      expect.objectContaining({
        params: {
          query: expect.objectContaining({ session_id: other.id, limit: 20 }),
        },
      }),
    ),
  );
});

it("keeps a missing saved ID visible and lets a failed search retry", async () => {
  http.GET.mockImplementation(async (_path, options) => {
    if (options.params.query.q) return response([]);
    throw new Error("Search unavailable");
  });
  mount("session", sessionId);
  await screen.findByText(
    "This destination is no longer available. Select another one.",
  );
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Session ID" }));
  await screen.findByText("Search unavailable");
  http.GET.mockResolvedValue(response([session]));
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await user.click(await screen.findByRole("option", { name: /Issue triage/ }));
  await waitFor(() =>
    expect(
      screen.queryByText(
        "This destination is no longer available. Select another one.",
      ),
    ).toBeNull(),
  );
});
