// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { ThreadRow } from "./thread-row";
import { ResultTracker, ResultsContext } from "./results";
import { NewConversationDrafts } from "./new-conversation";
import { NewDraftStore } from "./new-draft";
import { values } from "./draft";
import { TransportContext } from "../transport/context";
import { createTransport, type Schema } from "../transport/client";
let requests: Request[];
let fail: boolean;
let mountedThread: Schema<"ThreadSummary"> | undefined;
let queries: QueryClient;
let newDrafts: NewDraftStore;
let results: ResultTracker;
beforeEach(() => {
  requests = [];
  mountedThread = undefined;
  localStorage.clear();
  newDrafts = new NewDraftStore();
  results = new ResultTracker(createTransport("test", () => {}));
  fail = false;
  queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request.clone());
      let payload: unknown = {};
      if (fail) {
        payload = {
          error: {
            message: "Chat changed. Try again after refreshing.",
          },
        };
      } else if (request.method === "DELETE") {
        payload = ["thread-one"];
      } else if (request.method === "PATCH" && mountedThread) {
        const body = (await request.json()) as {
          patch?: Record<string, unknown>;
        };
        mountedThread = {
          ...mountedThread,
          ...body.patch,
          metadata_version: mountedThread.metadata_version + 1,
        };
        payload = mountedThread;
      }
      return new Response(JSON.stringify(payload), {
        status: fail ? 409 : 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
});
afterEach(() => {
  cleanup();
  queries.clear();
  newDrafts.dispose();
  vi.unstubAllGlobals();
});
function Location() {
  const location = useLocation();
  return (
    <>
      <output aria-label="Location">{location.pathname}</output>
      <output aria-label="Search">{location.search}</output>
    </>
  );
}
function mount({
  archived = false,
  running = false,
  selected = true,
  coordinator = false,
  live = false,
  starred = false,
  pinned = false,
  unread = false,
  worker = false,
  activeWorkerCount = 0,
  secondRow = false,
  path,
}: {
  archived?: boolean;
  running?: boolean;
  selected?: boolean;
  coordinator?: boolean;
  live?: boolean;
  starred?: boolean;
  pinned?: boolean;
  unread?: boolean;
  worker?: boolean;
  activeWorkerCount?: number;
  secondRow?: boolean;
  path?: string;
} = {}) {
  const row = {
    pending_decision: null,
    thread: {
      last_execution: null,
      thread_id: "thread-one",
      title: "Example",
      role: coordinator ? "coordinator" : worker ? "worker" : "ordinary",
      archived,
      starred,
      pinned,
      pinned_at: pinned ? "2026-12-02T00:00:00Z" : null,
      unread,
      read_state_version: unread ? 1 : 0,
      metadata_version: 3,
      configuration: {
        project_id: live ? null : "project-one",
        agent_source: {
          kind: live ? "live" : "configured",
          id: live ? "live" : "assistant",
        },
      },
      root_activity: { state: running ? "running" : "inactive" },
    },
  } as Schema<"ThreadActivityView">;
  mountedThread = row.thread;
  const view = (current: typeof row, workers: number) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={createTransport("test", () => {})}>
        <MemoryRouter
          initialEntries={[
            path ?? (selected ? "/threads/thread-one" : "/settings"),
          ]}
        >
          <NewConversationDrafts value={newDrafts}>
            <ResultsContext value={results}>
              <ThreadRow row={current} activeWorkerCount={workers} />
              {secondRow && (
                <ThreadRow
                  row={{
                    ...current,
                    thread: {
                      ...current.thread,
                      thread_id: "thread-two",
                      title: "Another chat",
                    },
                  }}
                />
              )}
            </ResultsContext>
          </NewConversationDrafts>
          <Location />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>
  );
  const rendered = render(view(row, activeWorkerCount));
  return {
    row,
    rerender: (current: typeof row, workers = activeWorkerCount) =>
      rendered.rerender(view(current, workers)),
  };
}
it("archives directly from the menu with its observed version and opens the New draft", async () => {
  mount();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Archive chat" }),
  );
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].method).toBe("PATCH");
  expect(await requests[0].json()).toEqual({
    expected_version: 3,
    patch: { archived: true },
  });
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe("/new"),
  );
});
it("keeps the persistent Live destination out of archive actions", async () => {
  mount({ live: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await screen.findByRole("menu");
  expect(screen.queryByRole("menuitem", { name: "Archive chat" })).toBeNull();
  expect(requests).toHaveLength(0);
});
it("does not change the current page when archiving another chat", async () => {
  mount({ selected: false });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Archive chat" }),
  );
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(screen.getByLabelText("Location").textContent).toBe("/settings");
});
it("restores an archived chat directly from the same menu", async () => {
  mount({ archived: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Restore chat" }),
  );
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(await requests[0].json()).toEqual({
    expected_version: 3,
    patch: { archived: false },
  });
  expect(screen.getByLabelText("Location").textContent).toBe(
    "/threads/thread-one",
  );
});
it("does not archive an active operation or silently retry a metadata conflict", async () => {
  mount({ running: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  const item = await screen.findByRole("menuitem", {
    name: "Archive chat",
  });
  expect(item.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(item);
  expect(requests).toHaveLength(0);
  cleanup();
  fail = true;
  mount();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Archive chat" }),
  );
  await screen.findByText("Chat changed. Try again after refreshing.");
  expect(requests).toHaveLength(1);
  expect(screen.getByLabelText("Location").textContent).toBe(
    "/threads/thread-one",
  );
});

it.each([false, true])(
  "detaches the singleton only after successful archive (failure=%s)",
  async (failure) => {
    fail = failure;
    const draft = newDrafts.get(new Map());
    draft.threadId = "thread-one";
    draft.created = true;
    draft.attempted = true;
    draft.composer.doc.getText("text").insert(0, "Retained after rejection");
    mount();
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Example" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Archive chat" }),
    );
    if (failure) {
      await screen.findByText("Chat changed. Try again after refreshing.");
      expect(newDrafts.current).toBe(draft);
    } else {
      await waitFor(() =>
        expect(newDrafts.current!.threadId).not.toBe("thread-one"),
      );
      expect(values(newDrafts.current!.composer.doc).prompt).toBe(
        "Retained after rejection",
      );
      expect(newDrafts.current!.attempted).toBe(false);
    }
  },
);

it.each([false, true])(
  "toggles a shared star while running without navigation (starred=%s)",
  async (starred) => {
    mount({ starred, running: true });
    expect(screen.queryByRole("button", { name: /Star chat:/ })).toBeNull();
    expect(!!screen.queryByRole("img", { name: "Starred chat: Example" })).toBe(
      starred,
    );
    expect(screen.getByText("Running")).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Example" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", {
        name: `${starred ? "Unstar" : "Star"} chat`,
      }),
    );
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(await requests[0].json()).toEqual({
      expected_version: 3,
      patch: { starred: !starred },
    });
    expect(screen.getByLabelText("Location").textContent).toBe(
      "/threads/thread-one",
    );
  },
);

it("keeps failed star changes explicit without showing an optimistic star", async () => {
  fail = true;
  mount();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Star chat" }),
  );
  await screen.findByText("Chat changed. Try again after refreshing.");
  expect(requests).toHaveLength(1);
  expect(
    screen.queryByRole("img", { name: "Starred chat: Example" }),
  ).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  expect(
    await screen.findByRole("menuitem", { name: "Star chat" }),
  ).toBeTruthy();
});

it("does not offer stars for coordinator workers", async () => {
  mount({ worker: true });
  expect(screen.queryByRole("button", { name: /Star chat/ })).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  expect(screen.queryByRole("menuitem", { name: "Star chat" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Pin chat" })).toBeNull();
});

it.each([false, true])(
  "toggles a shared pin while running without navigation (pinned=%s)",
  async (pinned) => {
    mount({ pinned, running: true });
    expect(screen.getByText("Running")).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Example" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", {
        name: `${pinned ? "Unpin" : "Pin"} chat`,
      }),
    );
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(await requests[0].json()).toEqual({
      expected_version: 3,
      patch: { pinned: !pinned },
    });
    expect(screen.getByLabelText("Location").textContent).toBe(
      "/threads/thread-one",
    );
  },
);

it("keeps failed pin changes explicit without optimistic updates and omits pin on Live threads", async () => {
  fail = true;
  mount();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Pin chat" }),
  );
  await screen.findByText("Chat changed. Try again after refreshing.");
  expect(requests).toHaveLength(1);
  cleanup();
  fail = false;
  mount({ live: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  expect(screen.queryByRole("menuitem", { name: "Pin chat" })).toBeNull();
});

it("opens a worker draft from a running Coordinator without sending it a message", async () => {
  mount({ coordinator: true, running: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "New worker" }),
  );
  expect(screen.getByLabelText("Location").textContent).toBe("/new");
  expect(screen.getByLabelText("Search").textContent).toBe(
    "?project=project-one&coordinator=thread-one",
  );
  expect(requests).toHaveLength(0);
});

it("keeps Coordinator identity and trailing activity through state changes", () => {
  const { row, rerender } = mount({ coordinator: true, activeWorkerCount: 2 });
  const link = screen.getByRole("link", { name: /Example.*Coordinator/ });
  const summary = within(link)
    .getByLabelText("2 workers active")
    .closest("small")!;
  expect(link.querySelector("svg")).toBeNull();

  row.thread.root_activity.state = "preparing";
  rerender(row, 2);
  expect(summary.textContent).toBe("2");
  const status = within(link).getByTitle("Preparing");
  const spinner = status.querySelector("svg");
  expect(spinner).not.toBeNull();

  row.thread.root_activity.state = "running";
  rerender(row, 1);
  expect(summary.textContent).toBe("1");
  expect(within(link).getByTitle("Running").querySelector("svg")).toBe(spinner);

  row.pending_decision = { kind: "question", count: 1 };
  rerender(row, 1);
  expect(within(link).getByTitle("Needs your answer")).toBe(status);
  expect(link.querySelectorAll("svg")).toHaveLength(1);

  row.pending_decision = null;
  row.thread.root_activity.state = "inactive";
  row.thread.last_execution = {
    execution_id: "receipt-failed",
    status: "failed",
    submitted_at: "2026-01-01T00:00:00Z",
  };
  rerender(row, 0);
  expect(within(link).getByTitle("Failed")).toBe(status);

  row.thread.last_execution = null;
  rerender(row, 0);
  expect(link.querySelector("small")).toBeNull();
  expect(link.querySelector("svg")).toBeNull();
  expect(screen.getByRole("link", { name: /Example.*Coordinator/ })).toBe(link);
});

it("finishes Star on confirmation without waiting for list refresh or invalidating history", async () => {
  const { row } = mount({ running: true });
  const detailKey = ["thread", "thread-one", "detail"];
  const historyKey = ["thread", "thread-one", "history", "saved-source"];
  queries.setQueryData(detailKey, { thread: row.thread });
  queries.setQueryData(historyKey, { pages: [{ messages: ["retained"] }] });
  // An unrelated Project's pending pagination must not keep Star busy.
  const invalidate = vi
    .spyOn(queries, "invalidateQueries")
    .mockReturnValue(new Promise(() => {}));
  let confirm!: () => void;
  const pending = new Promise<void>((resolve) => {
    confirm = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      await pending;
      return Response.json({
        ...row.thread,
        starred: true,
        metadata_version: 4,
        root_activity: { state: "inactive" },
      });
    }),
  );
  const actions = screen.getByRole("button", { name: "Actions for Example" });
  await userEvent.click(actions);
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Star chat" }),
  );
  await waitFor(() => expect(actions.getAttribute("aria-busy")).toBe("true"));
  expect(
    queries.getQueryData<Schema<"ThreadDetail">>(detailKey)?.thread.starred,
  ).toBe(false);
  confirm();
  await waitFor(() => expect(actions.getAttribute("aria-busy")).toBe("false"));
  const saved = queries.getQueryData<Schema<"ThreadDetail">>(detailKey)!.thread;
  expect(saved.starred).toBe(true);
  expect(saved.metadata_version).toBe(4);
  expect(saved.root_activity.state).toBe("running");
  await waitFor(() => expect(invalidate).toHaveBeenCalledTimes(1));
  expect(invalidate.mock.calls[0][0]?.queryKey).toEqual(detailKey);
  expect(queries.getQueryState(historyKey)?.isInvalidated).toBe(false);
  expect(document.activeElement).toBe(actions);
  invalidate.mockRestore();
});

it.each([false, true])(
  "confirms permanent deletion of a chat (archived=%s)",
  async (archived) => {
    mount({ archived });
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Example" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Delete chat" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Delete chat?" });
    expect(requests).toHaveLength(0);
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(requests).toHaveLength(0);
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Example" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Delete chat" }),
    );
    await userEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: "Delete chat",
      }),
    );
    await waitFor(() =>
      expect(screen.getByLabelText("Location").textContent).toBe("/new"),
    );
    expect(requests).toHaveLength(1);
    expect(requests[0].method).toBe("DELETE");
    expect(new URL(requests[0].url).searchParams.get("expected_version")).toBe(
      "3",
    );
  },
);

it("keeps deletion failures in the confirmation without navigating or retrying", async () => {
  fail = true;
  mount();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Delete chat" }),
  );
  await userEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Delete chat",
    }),
  );
  await screen.findByText("Chat changed. Try again after refreshing.");
  expect(screen.getByLabelText("Location").textContent).toBe(
    "/threads/thread-one",
  );
  expect(requests).toHaveLength(1);
});

it("allows stopping and deleting a running chat while hiding deletion for Live", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request.clone());
      const url = new URL(request.url);
      if (url.pathname === "/api/threads/thread-one/deletion") {
        return new Response(
          JSON.stringify({
            thread_id: "thread-one",
            expected_version: 3,
            role: "ordinary",
            worker_count: 0,
            archived_worker_count: 0,
            active_count: 1,
            active_worker_count: 0,
            active_items: [
              {
                thread_id: "thread-one",
                title: "Example",
                role: "ordinary",
                archived: false,
                active_root: true,
                active_subagents: 0,
                active_tools: 0,
              },
            ],
            workers_digest: "0".repeat(64),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (request.method === "DELETE") {
        return new Response(JSON.stringify(["thread-one"]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  mount({ running: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Delete chat" }),
  );
  const dialog = await screen.findByRole("dialog", { name: "Delete chat?" });
  await within(dialog).findByText("Running now (1)");
  await userEvent.click(
    within(dialog).getByRole("button", { name: "Stop and delete" }),
  );
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe("/new"),
  );
  const del = requests.find((r) => r.method === "DELETE");
  expect(del).toBeTruthy();
  const url = new URL(del!.url);
  expect(url.searchParams.get("stop_active")).toBe("true");
  expect(url.searchParams.get("delete_workers")).toBeNull();

  cleanup();
  mount({ live: true });
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await screen.findByRole("menu");
  expect(screen.queryByRole("menuitem", { name: "Delete chat" })).toBeNull();
});

it("marks unread without navigation, waits for confirmation, and keeps failure explicit", async () => {
  const { row } = mount({ running: true });
  let release!: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request.clone());
      await pending;
      return Response.json({
        ...row.thread,
        unread: true,
        read_state_version: 1,
      });
    }),
  );
  const actions = screen.getByRole("button", { name: "Actions for Example" });
  await userEvent.click(actions);
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Mark unread" }),
  );
  await waitFor(() => expect(actions.getAttribute("aria-busy")).toBe("true"));
  expect(screen.queryByRole("img", { name: "New result" })).toBeNull();
  expect(new URL(requests[0].url).pathname).toBe(
    "/api/threads/thread-one/unread",
  );
  expect(requests[0].method).toBe("POST");
  release();
  await screen.findByRole("img", { name: "New result" });
  expect(screen.getByLabelText("Location").textContent).toBe(
    "/threads/thread-one",
  );
  expect(document.activeElement).toBe(actions);
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json(
        { error: { message: "Reading state unavailable" } },
        { status: 503 },
      ),
    ),
  );
  await userEvent.click(actions);
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Mark unread" }),
  );
  await screen.findByText("Reading state unavailable");
  expect(results.isUnread("thread-one")).toBe(true);
});

it.each(["reopen", "new completion"])(
  "resumes automatic reading after %s but keeps the open chat's manual mark",
  async (next) => {
    const { row } = mount();
    const threadId = row.thread.thread_id;
    const completion = {
      version: 1,
      run_id: "run-one",
      continuation_id: "a".repeat(64),
      completed_at: "2026-11-30T00:00:00Z",
    };
    const marked = {
      ...row.thread,
      completion,
      unread: true,
      read_state_version: 2,
    };
    act(() =>
      results.observe({ ...marked, unread: false, read_state_version: 1 }),
    );
    const leave = results.registerReadView(threadId);
    const read = vi.fn();
    let finishMark!: () => void;
    const marking = new Promise<void>((resolve) => {
      finishMark = resolve;
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname;
        if (path.endsWith("/unread")) {
          await marking;
          return Response.json(marked);
        }
        if (path === "/api/threads/read") {
          const { threads } = await request.json();
          read(threads[0]);
          return Response.json({ threads: [], total: 0 });
        }
        return Response.json({});
      }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Actions for Example" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Mark unread" }),
    );
    // A real-time refresh may observe the write before its own response settles.
    act(() => results.observe(marked));
    await results.acknowledge(threadId, 1, 2);
    expect(read).not.toHaveBeenCalled();
    finishMark();
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Actions for Example" })
          .getAttribute("aria-busy"),
      ).not.toBe("true"),
    );
    await screen.findByRole("img", { name: "New result" });
    await results.acknowledge(threadId, 1, 2);
    expect(read).not.toHaveBeenCalled();
    if (next === "reopen") {
      leave();
      results.registerReadView(threadId);
      await results.acknowledge(threadId, 1, 2);
      expect(read).toHaveBeenCalledExactlyOnceWith({
        thread_id: threadId,
        completion_version: 1,
        read_state_version: 2,
      });
    } else {
      act(() =>
        results.observe({
          ...marked,
          read_state_version: 3,
          completion: { ...completion, version: 2 },
        }),
      );
      await results.acknowledge(threadId, 2, 3);
      expect(read).toHaveBeenCalledExactlyOnceWith({
        thread_id: threadId,
        completion_version: 2,
        read_state_version: 3,
      });
    }
  },
);

it("hides Mark unread and the unread dot on Coordinator workers while keeping Mark unread on Coordinators", async () => {
  mount({ worker: true, unread: true });
  expect(screen.queryByRole("img", { name: "New result" })).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await screen.findByRole("menu");
  expect(screen.queryByRole("menuitem", { name: "Mark unread" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Star chat" })).toBeNull();

  cleanup();
  mount({ coordinator: true, unread: true });
  expect(screen.getByRole("img", { name: "New result" })).toBeTruthy();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for Example" }),
  );
  await screen.findByRole("menuitem", { name: "Mark unread" });
});

it("keeps one row menu open on repeat and cross-row right-clicks, and dismisses it normally", async () => {
  mount({ secondRow: true });
  const user = userEvent.setup();
  const example = screen.getByRole("link", { name: "Example" });
  const another = screen.getByRole("link", { name: "Another chat" });
  const rightClick = (target: HTMLElement) =>
    user.pointer({ keys: "[MouseRight]", target });
  const actions = (title: string) =>
    screen.getByRole("button", { name: `Actions for ${title}` });

  expect(fireEvent.contextMenu(example)).toBe(false);
  await screen.findByRole("menuitem", { name: "Archive chat" });
  await rightClick(example);
  expect(actions("Example").getAttribute("aria-expanded")).toBe("true");

  await rightClick(another);
  expect(actions("Example").getAttribute("aria-expanded")).toBe("false");
  expect(actions("Another chat").getAttribute("aria-expanded")).toBe("true");
  expect(screen.getAllByRole("menu")).toHaveLength(1);

  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  expect(document.activeElement).toBe(another);
  await rightClick(another);
  await screen.findByRole("menu");
  await user.click(screen.getByLabelText("Location"));
  await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  expect(screen.getByLabelText("Location").textContent).toBe(
    "/threads/thread-one",
  );
  expect(requests).toHaveLength(0);
});

it.each(["right-click", "three-dot button"])(
  "restores an archived Coordinator from its %s menu",
  async (entry) => {
    mount({ archived: true, coordinator: true });
    const user = userEvent.setup();
    if (entry === "right-click") {
      await user.pointer({
        keys: "[MouseRight]",
        target: screen.getByRole("link", {
          name: /Example.*Coordinator.*Archived/,
        }),
      });
    } else {
      await user.click(
        screen.getByRole("button", { name: "Actions for Example" }),
      );
    }
    await user.click(
      await screen.findByRole("menuitem", { name: "Restore chat" }),
    );
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0].method).toBe("PATCH");
    expect(await requests[0].json()).toEqual({
      expected_version: 3,
      patch: { archived: false },
    });
    expect(screen.getByLabelText("Location").textContent).toBe(
      "/threads/thread-one",
    );
  },
);

it("disables archiving an unarchived Coordinator with active workers while keeping Restore available", async () => {
  mount({ coordinator: true, activeWorkerCount: 1 });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  expect(
    (
      await screen.findByRole("menuitem", { name: "Archive chat" })
    ).getAttribute("aria-disabled"),
  ).toBe("true");
  cleanup();

  mount({ coordinator: true, archived: true, activeWorkerCount: 1 });
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  expect(
    (
      await screen.findByRole("menuitem", { name: "Restore chat" })
    ).getAttribute("aria-disabled"),
  ).toBeNull();
});

it("hides unread dots and Mark unread on anchored archived rows without clearing durable unread state", async () => {
  const { row } = mount({ coordinator: true, archived: true, unread: true });
  results.observe(row.thread);
  expect(screen.queryByRole("img", { name: "New result" })).toBeNull();
  expect(results.isUnread(row.thread.thread_id)).toBe(true);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  await screen.findByRole("menuitem", { name: "Restore chat" });
  expect(screen.queryByRole("menuitem", { name: "Mark unread" })).toBeNull();
});

it("previews Coordinator workers and active items, resets errors on refresh, handles races, and stops and deletes in one confirmed action", async () => {
  let workerCount = 3;
  let archivedWorkerCount = 1;
  let activeCount = 2;
  let activeItems = [
    {
      thread_id: "worker-1",
      title: "Fix API",
      role: "worker",
      archived: false,
      active_root: true,
      active_subagents: 0,
      active_tools: 0,
    },
  ];
  let digest = "a".repeat(64);
  let nextDeleteMode: "workers_conflict" | "run_active" | "ok" =
    "workers_conflict";
  let releasePreview: (() => void) | null = null;
  let holdFirstPreview = true;

  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request.clone());
      const url = new URL(request.url);
      if (url.pathname === "/api/threads/thread-one/deletion") {
        if (holdFirstPreview) {
          holdFirstPreview = false;
          await new Promise<void>((resolve) => {
            releasePreview = resolve;
          });
        }
        return new Response(
          JSON.stringify({
            thread_id: "thread-one",
            expected_version: 3,
            role: "coordinator",
            worker_count: workerCount,
            archived_worker_count: archivedWorkerCount,
            active_count: activeCount,
            active_worker_count: activeCount,
            active_items: activeItems,
            workers_digest: digest,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (request.method === "DELETE") {
        if (nextDeleteMode === "workers_conflict") {
          nextDeleteMode = "run_active";
          workerCount = 4;
          digest = "b".repeat(64);
          return new Response(
            JSON.stringify({
              error: {
                code: "thread_workers_conflict",
                message:
                  "This Coordinator's worker chats changed. Review them before deleting.",
              },
            }),
            { status: 409, headers: { "Content-Type": "application/json" } },
          );
        }
        if (nextDeleteMode === "run_active") {
          nextDeleteMode = "ok";
          activeCount = 1;
          activeItems = [
            {
              thread_id: "worker-2",
              title: "Archived runner",
              role: "worker",
              archived: true,
              active_root: false,
              active_subagents: 0,
              active_tools: 1,
            },
          ];
          return new Response(
            JSON.stringify({
              error: {
                code: "thread_run_active",
                message:
                  "Wait for active worker chats, subagents, and tools to finish before deleting.",
              },
            }),
            { status: 409, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify([
            "thread-one",
            "worker-1",
            "worker-2",
            "worker-3",
            "worker-4",
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );

  const draft = newDrafts.get(new Map());
  draft.coordinatorThreadId = "thread-one";
  draft.composer.doc.getText("text").insert(0, "Unsent worker prompt");

  mount({
    coordinator: true,
    path: "/new?project=project-one&coordinator=thread-one",
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Delete chat" }),
  );

  // Loading state avoids flashing single-chat copy before preview resolves.
  const dialog = await screen.findByRole("dialog", { name: "Delete chat?" });
  expect(dialog.textContent).toContain("Checking chat and worker status…");
  expect(dialog.textContent).not.toContain("will be deleted for everyone");
  expect(
    (
      within(dialog).getByRole("button", {
        name: "Delete chat",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);

  releasePreview!();

  // Active preview discloses archived count, active items with inspectable links, overflow, and Stop and delete all.
  await within(dialog).findByText("Running now (2)");
  expect(dialog.textContent).toContain("including 1 archived");
  expect(dialog.textContent).toContain("+1 more running");
  const activeLink = within(dialog).getByRole("link", {
    name: /Fix API.*Running/,
  });
  expect(activeLink.getAttribute("href")).toBe("/threads/worker-1");
  expect(
    (
      within(dialog).getByRole("button", {
        name: "Stop and delete all",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(false);

  // Cancel leaves chats untouched.
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(requests.filter((r) => r.method === "DELETE")).toHaveLength(0);

  // Reopen, settle workers via Refresh, hit worker-set conflict, then idle-to-active race, then stop and delete.
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Delete chat" }),
  );
  const reopened = await screen.findByRole("dialog", { name: "Delete chat?" });
  await within(reopened).findByText("Running now (2)");

  activeCount = 0;
  activeItems = [];
  await user.click(within(reopened).getByRole("button", { name: "Refresh" }));
  await within(reopened).findByRole("button", {
    name: "Delete chat and 3 workers",
  });

  // Worker-set change race refreshes digest and count.
  await user.click(
    within(reopened).getByRole("button", { name: "Delete chat and 3 workers" }),
  );
  await within(reopened).findByText(
    "This Coordinator's worker chats changed. Review them before deleting.",
  );
  await within(reopened).findByRole("button", {
    name: "Delete chat and 4 workers",
  });

  // Idle-to-active race sends stop_active=false, fails without silently stopping, and reveals active archived item.
  await user.click(
    within(reopened).getByRole("button", { name: "Delete chat and 4 workers" }),
  );
  await within(reopened).findByText("Running now (1)");
  expect(
    within(reopened).getByRole("link", {
      name: /Archived runner.*Tools · Archived/,
    }),
  ).toBeTruthy();

  // Explicit Refresh clears stale deletion error banner.
  await user.click(within(reopened).getByRole("button", { name: "Refresh" }));
  await waitFor(() =>
    expect(
      within(reopened).queryByText(/Wait for active worker chats/),
    ).toBeNull(),
  );

  // Confirm Stop and delete all: sends stop_active=true + fresh workers_digest, clears live ?coordinator= URL param.
  await user.click(
    within(reopened).getByRole("button", { name: "Stop and delete all" }),
  );
  await waitFor(() =>
    expect(screen.getByLabelText("Search").textContent).toBe(
      "?project=project-one",
    ),
  );
  expect(screen.getByLabelText("Location").textContent).toBe("/new");

  const deletes = requests.filter((r) => r.method === "DELETE");
  expect(deletes).toHaveLength(3);
  const secondUrl = new URL(deletes[1].url);
  expect(secondUrl.searchParams.get("stop_active")).toBeNull();
  const finalUrl = new URL(deletes[2].url);
  expect(finalUrl.searchParams.get("expected_version")).toBe("3");
  expect(finalUrl.searchParams.get("delete_workers")).toBe("true");
  expect(finalUrl.searchParams.get("workers_digest")).toBe("b".repeat(64));
  expect(finalUrl.searchParams.get("stop_active")).toBe("true");
  expect(newDrafts.current?.coordinatorThreadId).toBeUndefined();
  expect(values(newDrafts.current!.composer.doc).prompt).toBe(
    "Unsent worker prompt",
  );
});

it("disables confirmation and hides stale active items when preview refresh fails", async () => {
  let failPreview = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request.clone());
      const url = new URL(request.url);
      if (url.pathname === "/api/threads/thread-one/deletion") {
        if (failPreview) {
          return new Response(
            JSON.stringify({
              error: { code: "internal_error", message: "Preview unavailable" },
            }),
            { status: 500, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            thread_id: "thread-one",
            expected_version: 3,
            role: "coordinator",
            worker_count: 1,
            archived_worker_count: 0,
            active_count: 1,
            active_worker_count: 1,
            active_items: [
              {
                thread_id: "worker-1",
                title: "Stale runner",
                role: "worker",
                archived: false,
                active_root: true,
                active_subagents: 0,
                active_tools: 0,
              },
            ],
            workers_digest: "c".repeat(64),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );

  mount({ coordinator: true });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Delete chat" }),
  );
  const dialog = await screen.findByRole("dialog", { name: "Delete chat?" });
  await within(dialog).findByText("Running now (1)");

  failPreview = true;
  await user.click(within(dialog).getByRole("button", { name: "Refresh" }));
  await within(dialog).findByText("Preview unavailable");
  expect(within(dialog).queryByText("Running now (1)")).toBeNull();
  expect(within(dialog).queryByText("Stale runner")).toBeNull();
  expect(
    (
      within(dialog).getByRole("button", {
        name: "Delete chat",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
});

it("adopts promoted Coordinator role from preview and disables active links while deleting", async () => {
  let deleteCalls = 0;
  let releaseDelete: (() => void) | null = null;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request.clone());
      const url = new URL(request.url);
      if (url.pathname === "/api/threads/thread-one/deletion") {
        return new Response(
          JSON.stringify({
            thread_id: "thread-one",
            expected_version: 4,
            role: "coordinator",
            worker_count: 1,
            archived_worker_count: 0,
            active_count: 1,
            active_worker_count: 1,
            active_items: [
              {
                thread_id: "worker-promoted",
                title: "Promoted worker",
                role: "worker",
                archived: false,
                active_root: true,
                active_subagents: 0,
                active_tools: 0,
              },
            ],
            workers_digest: "d".repeat(64),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (request.method === "DELETE") {
        deleteCalls += 1;
        if (deleteCalls === 1) {
          return new Response(
            JSON.stringify({
              error: {
                code: "thread_workers_conflict",
                message: "This Coordinator manages worker chats.",
              },
            }),
            { status: 409, headers: { "Content-Type": "application/json" } },
          );
        }
        await new Promise<void>((resolve) => {
          releaseDelete = resolve;
        });
        return new Response(JSON.stringify(["thread-one", "worker-promoted"]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );

  // Thread initially rendered as ordinary before being promoted to Coordinator.
  mount({ coordinator: false });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Actions for Example" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Delete chat" }),
  );
  const dialog = await screen.findByRole("dialog", { name: "Delete chat?" });
  await user.click(within(dialog).getByRole("button", { name: "Delete chat" }));

  // Preview reports role="coordinator"; confirm button switches to Stop and delete all.
  await within(dialog).findByText("Running now (1)");
  expect(
    within(dialog).getByRole("link", { name: /Promoted worker.*Running/ }),
  ).toBeTruthy();

  await user.click(
    within(dialog).getByRole("button", { name: "Stop and delete all" }),
  );
  // While deletion is pending, the active item is no longer an interactive link.
  await waitFor(() =>
    expect(
      within(dialog).queryByRole("link", { name: /Promoted worker/ }),
    ).toBeNull(),
  );
  expect(within(dialog).getByText("Promoted worker")).toBeTruthy();

  releaseDelete!();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const deletes = requests.filter((r) => r.method === "DELETE");
  expect(deletes).toHaveLength(2);
  const secondUrl = new URL(deletes[1].url);
  expect(secondUrl.searchParams.get("expected_version")).toBe("4");
  expect(secondUrl.searchParams.get("delete_workers")).toBe("true");
  expect(secondUrl.searchParams.get("workers_digest")).toBe("d".repeat(64));
  expect(secondUrl.searchParams.get("stop_active")).toBe("true");
});
