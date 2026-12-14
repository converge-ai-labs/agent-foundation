// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { TransportContext } from "../transport/context";
import { createTransport } from "../transport/client";
import { ScheduleNavigation, SchedulesPage } from "./pages";

const queries = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
afterEach(() => {
  cleanup();
  queries.clear();
  vi.unstubAllGlobals();
});

it("prioritizes attention, filters the list, and submits current cadence values instead of a preview response", async () => {
  const calls: Array<{ url: URL; method: string; body?: unknown }> = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      const method = request.method;
      const body = method === "POST" ? await request.json() : undefined;
      calls.push({ url, method, body });
      const response =
        url.pathname === "/api/schedules/summary"
          ? {
              attention_count: 2,
              unread_count: 9,
              running_count: 1,
              by_thread_counts: {},
            }
          : url.pathname === "/api/selectors"
            ? { agents: [], models: [] }
            : url.pathname === "/api/projects"
              ? []
              : url.pathname === "/api/schedules/preview"
                ? {
                    rule: { kind: "interval", interval_seconds: 120 },
                    timezone: "UTC",
                    fire_times: [
                      "2030-01-01T00:00:00Z",
                      "2030-01-01T01:00:00Z",
                      "2030-01-01T02:00:00Z",
                    ],
                  }
                : { items: [], next_cursor: null };
      return Response.json(response);
    }),
  );
  const transport = createTransport("test", () => {});
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        <MemoryRouter initialEntries={["/schedules"]}>
          <ScheduleNavigation />
          <SchedulesPage />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  expect(
    (await screen.findByRole("link", { name: "Schedules: 2 need attention" }))
      .textContent,
  ).toBe("Schedules");
  expect(screen.queryByRole("link", { name: /9 unread/ })).toBeNull();
  fireEvent.click(screen.getByText("Paused", { exact: true }));
  await waitFor(() =>
    expect(
      calls.some(
        ({ url }) =>
          url.pathname === "/api/schedules" &&
          url.searchParams.get("status") === "paused",
      ),
    ).toBe(true),
  );

  fireEvent.click(screen.getByRole("button", { name: "New schedule" }));
  const dialog = within(await screen.findByRole("dialog"));
  fireEvent.change(dialog.getByLabelText("Name"), {
    target: { value: "Review results" },
  });
  fireEvent.change(dialog.getByLabelText("Prompt"), {
    target: { value: "Summarize new results" },
  });
  fireEvent.click(dialog.getByText("Interval", { exact: true }));
  fireEvent.change(dialog.getByLabelText("Max runs"), {
    target: { value: "3" },
  });
  expect(await dialog.findAllByRole("listitem")).toHaveLength(3);
  expect(
    calls.find(({ url }) => url.pathname === "/api/schedules/preview")?.body,
  ).toEqual({
    rule: { kind: "interval", interval_seconds: 3600 },
  });
  expect(dialog.getByLabelText("Every")).toHaveProperty("value", "1");
  expect(dialog.getByLabelText("Time unit")).toHaveProperty("value", "hours");
  fireEvent.change(dialog.getByLabelText("Time unit"), {
    target: { value: "minutes" },
  });
  fireEvent.change(dialog.getByLabelText("Every"), { target: { value: "3" } });
  fireEvent.click(dialog.getByRole("button", { name: "Create schedule" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(
    calls.find(
      ({ url, method }) =>
        url.pathname === "/api/schedules" && method === "POST",
    )?.body,
  ).toMatchObject({
    name: "Review results",
    rule: { kind: "interval", interval_seconds: 180 },
    target: { mode: "new_thread" },
    max_runs: 3,
  });
  transport.close();
});
