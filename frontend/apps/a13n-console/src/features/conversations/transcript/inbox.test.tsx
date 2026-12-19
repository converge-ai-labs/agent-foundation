import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { createClient, type Client } from "../../../service-client";
import { fixtureSession, fixtureThread } from "./fixture";
import { ThreadInbox } from "./inbox";

let client: Client;
vi.mock("../../../auth/context", () => ({ useClient: () => client }));
vi.mock("../../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "workspace" },
    basePath: "/workspace",
    can: () => true,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
afterEach(() => {
  cleanup();
  client.close();
});

const entry = (id: string, text: string) => ({
  id,
  thread_id: "thr_1",
  kind: "message",
  delivery: "next_run",
  status: "pending",
  position: 1,
  input: { content: [{ type: "text", text }] },
  agent_id: "agt_1",
  agent_revision_id: null,
  assigned_run_id: null,
  child_run_id: null,
  origin_run_id: null,
  options: {},
  principal_id: "usr_1",
  failure: null,
  incorporated_checkpoint_seq: null,
  created_at: "2026-09-01T00:00:00Z",
  finished_at: null,
});

function mount(
  requests: Request[],
  respond: (request: Request) => Response | Promise<Response>,
) {
  client = createClient({
    baseUrl: "https://service.example",
    auth: { type: "session", csrfToken: "csrf-fixture" },
    fetch: async (input, init) => {
      const request = new Request(input, init);
      if (new URL(request.url).pathname.endsWith("/sessions/ses_1"))
        return Response.json(fixtureSession());
      requests.push(request);
      return respond(request);
    },
  });
  const cache = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const view = (version: number) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <ThreadInbox thread={fixtureThread({ version })} />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(view(4));
  return (version: number) => rerender(view(version));
}

it("withdraws a pending message against the Thread it was read with", async () => {
  const requests: Request[] = [];
  let withdrawn = false;
  mount(requests, (request) => {
    if (request.method === "DELETE") {
      withdrawn = true;
      return Response.json({
        thread: fixtureThread({ version: 5 }),
        entry: { ...entry("inb_1", "Queued input"), status: "withdrawn" },
        run: null,
      });
    }
    return Response.json({
      items: withdrawn ? [] : [entry("inb_1", "Queued input")],
      next_cursor: null,
    });
  });
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: /Queued messages/ }),
  );
  expect(await screen.findByText("Queued input")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Run next message" })).toBeNull();
  const list = requests.find((request) => request.method === "GET")!;
  expect(new URL(list.url).searchParams.getAll("status")).toEqual(["pending"]);
  await user.click(
    await screen.findByRole("button", { name: "Queued message actions" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  await user.click(
    await screen.findByRole("button", { name: "Delete queued message" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: /Queued messages/ }),
    ).toBeNull(),
  );
  const removal = requests.find((request) => request.method === "DELETE")!;
  expect(new URL(removal.url).pathname).toBe(
    "/api/v1/threads/thr_1/inbox/inb_1",
  );
  expect(removal.headers.get("If-Match")).toBe('"thr_1:4"');
  expect(requests.filter(({ method }) => method !== "GET")).toEqual([removal]);
});

it("reorders pending messages as one order against the Thread", async () => {
  const requests: Request[] = [];
  mount(requests, (request) =>
    request.method === "PUT"
      ? Response.json(fixtureThread({ version: 5 }))
      : Response.json({
          items: [entry("inb_1", "First"), entry("inb_2", "Second")],
          next_cursor: null,
        }),
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: /Queued messages/ }),
  );
  await screen.findByText("Second");
  await user.click(
    screen.getAllByRole("button", { name: "Move message up" })[1]!,
  );
  await waitFor(() =>
    expect(requests.some((request) => request.method === "PUT")).toBe(true),
  );
  const order = requests.find((request) => request.method === "PUT")!;
  expect(new URL(order.url).pathname).toBe("/api/v1/threads/thr_1/inbox/order");
  expect(order.headers.get("If-Match")).toBe('"thr_1:4"');
  expect(await order.json()).toEqual({ entry_ids: ["inb_2", "inb_1"] });
});

function deferredResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

it.each([false, true])(
  "does not carry an in-flight order into a newer Thread version (paginated: %s)",
  async (paginated) => {
    const requests: Request[] = [];
    const old = deferredResponse();
    const current = deferredResponse();
    const first = entry("inb_1", "First");
    const second = entry("inb_2", "Second");
    const third = entry("inb_3", "Third");
    let originVersion = 4;
    const setVersion = mount(requests, (request) => {
      if (request.method === "PUT")
        return Response.json(fixtureThread({ version: 6 }));
      if (originVersion === 5) return current.promise;
      if (paginated && !new URL(request.url).searchParams.has("cursor"))
        return Response.json({
          items: [first, second],
          next_cursor: "old_page",
        });
      return old.promise;
    });
    await waitFor(() => expect(requests).toHaveLength(paginated ? 2 : 1));
    // A concurrent permutation arrives on the Thread stream while the prior
    // inbox read (possibly its last page) is still unresolved.
    originVersion = 5;
    setVersion(5);
    await waitFor(() => expect(requests).toHaveLength(paginated ? 3 : 2));
    await act(async () =>
      old.resolve(
        Response.json({
          items: paginated ? [third] : [first, second, third],
          next_cursor: null,
        }),
      ),
    );
    expect(
      screen.queryByRole("button", { name: /Queued messages/ }),
    ).toBeNull();
    current.resolve(
      Response.json({ items: [second, first, third], next_cursor: null }),
    );
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", { name: /Queued messages/ }),
    );
    await screen.findByText("Third");
    await user.click(
      screen.getAllByRole("button", { name: "Move message up" })[2]!,
    );
    await waitFor(() =>
      expect(requests.some(({ method }) => method === "PUT")).toBe(true),
    );
    const order = requests.find(({ method }) => method === "PUT")!;
    expect(order.headers.get("If-Match")).toBe('"thr_1:5"');
    expect(await order.json()).toEqual({
      entry_ids: ["inb_2", "inb_3", "inb_1"],
    });
  },
);

const missingEntry = {
  id: "inb_repair",
  kind: "inbox_entry",
  reason: "configuration_unavailable",
};

it("keeps a later page’s unavailable entries and blocks whole-queue reordering", async () => {
  const requests: Request[] = [];
  mount(requests, (request) => {
    const cursor = new URL(request.url).searchParams.get("cursor");
    return cursor
      ? Response.json({
          items: [],
          unavailable: [missingEntry],
          next_cursor: null,
        })
      : Response.json({
          items: [entry("inb_1", "First"), entry("inb_2", "Second")],
          next_cursor: "page_2",
        });
  });
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: /Queued messages/ }),
  );
  expect(await screen.findByText("Second")).toBeTruthy();
  expect(screen.getByText(/Not all messages could be read/)).toBeTruthy();
  expect(screen.getByText(/Reordering is paused/)).toBeTruthy();
  const repair = screen.getByText("Repair details");
  const details = repair.closest("details")!;
  expect(details.open).toBe(false);
  await user.click(repair);
  expect(details.open).toBe(true);
  expect(screen.getByText(missingEntry.id)).toBeTruthy();
  expect(screen.getByText(/Share these entry IDs/)).toBeTruthy();
  const move = screen.getAllByRole("button", { name: "Move message up" })[1]!;
  expect(move.hasAttribute("disabled")).toBe(true);
  await user.click(move);
  expect(requests.every(({ method }) => method === "GET")).toBe(true);
  // A single-entry withdrawal remains available.
  await user.click(
    screen.getAllByRole("button", { name: "Queued message actions" })[0]!,
  );
  expect(await screen.findByRole("menuitem", { name: "Delete" })).toBeTruthy();
});

it("shows repair information when no entry in the selected state is readable", async () => {
  const requests: Request[] = [];
  mount(requests, () =>
    Response.json({
      items: [],
      unavailable: [missingEntry],
      next_cursor: null,
    }),
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: /Queued messages/ }),
  );
  expect(
    await screen.findByText("Not all messages could be read."),
  ).toBeTruthy();
  expect(screen.queryByText(/Reordering is paused/)).toBeNull();
  expect(screen.getByText("Repair details").closest("details")!.open).toBe(
    false,
  );
  expect(screen.queryByText("No messages in this inbox state.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Move message up" })).toBeNull();
});

it("does not flash a queue while loading or show a known-empty queue", async () => {
  const requests: Request[] = [];
  mount(requests, () => Response.json({ items: [], next_cursor: null }));
  expect(screen.queryByRole("button", { name: /Queued messages/ })).toBeNull();
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: /Queued messages/ }),
    ).toBeNull(),
  );
});
