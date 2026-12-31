// @vitest-environment jsdom
import { i18n } from "../i18n";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { expectWarning } from "../../tests/expected-warnings";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { parse } from "yaml";
import { TransportContext } from "../transport/context";
import { createTransport } from "../transport/client";
import { useThreadOwners } from "./queries";
import { ConversationNavigation } from "./navigation";
import { ChatSearchProvider } from "./chat-search";
import { useLiveWorkbench } from "../shell/presence";
import { watchSummary } from "../transport/events";
import { ResultTracker, ResultsContext } from "./results";
import { ConnectivityContext } from "../shell/connection";
import { ConnectivityStore } from "../transport/connectivity";
import { isConnectionError } from "../transport/client";
import type { Schema } from "../transport/client";
import { UnsentProvider, useTrackUnsent } from "./unsent";
import { BOT_THREAD_ID } from "../bot-identity";
import { ThreadDraft } from "./draft";

const checking = new ConnectivityStore(isConnectionError, () => {});

vi.mock("../transport/events", () => ({ watchSummary: vi.fn(() => () => {}) }));

const projects = [
  { project_id: "project-one", name: "One", roots: ["/one"], position: 0 },
  { project_id: "project-two", name: "Two", roots: ["/two"], position: 1 },
];
function thread(id: string, project: string | null = "project-one") {
  return {
    thread_id: id,
    title: id,
    configuration: {
      project_id: project,
      version: 1,
      agent_source: { kind: "agent", id: "assistant" },
    },
    root_activity: { state: "inactive" },
    archived: false,
    starred: false,
    pinned: false,
    pinned_at: null as string | null,
    unread: false,
    read_state_version: 0,
    metadata_version: 1,
    touched_at: undefined as string | undefined,
    role: "ordinary" as Schema<"ThreadSummary">["role"],
    coordinator_thread_id: null as string | null,
    auto_followup: null as boolean | null,
    unarchived_worker_count: undefined as number | undefined,
  };
}
function withWorkerCount(
  item: ReturnType<typeof thread>,
): ReturnType<typeof thread> {
  return {
    ...item,
    unarchived_worker_count:
      item.unarchived_worker_count ??
      new Set(
        [...workerThreads, ...activeThreads]
          .filter(
            (worker) =>
              !worker.archived &&
              worker.coordinator_thread_id === item.thread_id,
          )
          .map((worker) => worker.thread_id),
      ).size,
  };
}
function page(
  ids: string[],
  next: string | null = null,
  project: string | null = "project-one",
) {
  return {
    starred_rows: starredThreads
      .filter(
        (item) =>
          item.configuration.project_id === project &&
          item.starred &&
          !item.pinned &&
          !item.archived,
      )
      .map((item) => ({
        thread: withWorkerCount(item),
        project_name: project ?? "No project",
      })),
    active_rows: activeThreads
      .filter(
        (item) => item.configuration.project_id === project && !item.pinned,
      )
      .map((item) => ({
        ...metadataRows[item.thread_id],
        thread: withWorkerCount(item),
        project_name: project ?? "No project",
      })),
    rows: ids
      .filter(
        (id) =>
          !pinnedThreads.some(
            (item) => item.thread_id === id && item.pinned && !item.archived,
          ),
      )
      .map((id) => ({
        ...metadataRows[id],
        thread: thread(id, project),
        project_name: project ?? "No project",
      })),
    next_cursor: next,
    total: 7,
  };
}
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
let unsentDrafts: Schema<"DraftSummary">[];
let unsentThreads: ReturnType<typeof thread>[];
let inboxUnread: number;
let activity: URL[];
let activeThreads: ReturnType<typeof thread>[];
let starredThreads: ReturnType<typeof thread>[];
let pinnedThreads: ReturnType<typeof thread>[];
let writes: Request[];
let lookups: string[][];
let coordinators: ReturnType<typeof thread>[];
let offPageOwners: Set<string>;
let workerThreads: ReturnType<typeof thread>[];
let failMore: boolean;
let failSave: boolean;
let failResultLookup: boolean;
let failResultRead: boolean;
let cwd: string;
let pauseMore: Promise<void> | null;
let pauseActivity: Promise<void> | null;
let pausePinned: Promise<void> | null;
let pageAborted: boolean;
let recentTitle: string;
let recentThreads: ReturnType<typeof thread>[];
let queryClient: QueryClient;
let statusPage: (later: boolean) => unknown;
let metadataRows: Record<string, Partial<Schema<"ThreadActivityView">>>;
let readAcks: Schema<"ThreadReadReceipt">[][];
beforeEach(async () => {
  await i18n.changeLanguage("en");
  localStorage.clear();
  unsentDrafts = [];
  unsentThreads = [];
  inboxUnread = 0;
  activity = [];
  metadataRows = {};
  readAcks = [];
  statusPage = () => ({
    rows: [],
    pending_rows: [],
    active_rows: [],
    total: 0,
  });
  activeThreads = [];
  starredThreads = [];
  pinnedThreads = [];
  writes = [];
  lookups = [];
  coordinators = [];
  offPageOwners = new Set();
  workerThreads = [];
  failMore = false;
  failSave = false;
  failResultLookup = false;
  failResultRead = false;
  cwd = "/outside";
  pauseMore = null;
  pauseActivity = null;
  pausePinned = null;
  pageAborted = false;
  recentTitle = "Recent 1";
  recentThreads = [
    {
      ...thread("Newest chat", "project-two"),
      touched_at: "2026-10-30T02:00:00Z",
    },
    { ...thread("Older chat"), touched_at: "2026-10-30T01:00:00Z" },
  ];

  vi.mocked(watchSummary).mockClear();
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/drafts") return json(unsentDrafts);
      if (url.pathname === "/api/bot") return json({ enabled: true });
      if (url.pathname === "/api/inbox")
        return json({ items: [], unread_count: inboxUnread });
      if (
        url.pathname === "/api/threads/activity/lookup" &&
        unsentThreads.length
      ) {
        const body = await request.json();
        return json(
          unsentThreads
            .filter((item) => body.thread_ids.includes(item.thread_id))
            .map((item) => ({
              thread: withWorkerCount(item),
              project_name: "One",
            })),
        );
      }
      if (request.method === "GET") {
        const unsent = unsentThreads.find(
          (item) => url.pathname === `/api/threads/${item.thread_id}`,
        );
        if (unsent) return json({ thread: withWorkerCount(unsent) });
      }
      if (url.pathname === "/api/threads/read") {
        if (failResultRead)
          return json({ error: { message: "Unavailable" } }, 503);
        const body = await request.json();
        readAcks.push(body.threads);
        return json({
          threads: body.threads.map((receipt: Schema<"ThreadReadReceipt">) => ({
            ...thread(receipt.thread_id),
            ...[...activeThreads, ...workerThreads].find(
              (row) => row.thread_id === receipt.thread_id,
            ),
            unread: false,
            read_state_version: receipt.read_state_version + 1,
          })),
          total: body.threads.length,
        });
      }
      if (
        url.pathname === "/api/threads" &&
        url.searchParams.get("unread") === "true"
      )
        return json({ threads: [], total: 0 });
      if (url.pathname === "/api/threads/lookup") {
        if (failResultLookup)
          return json({ error: { message: "Unavailable" } }, 503);
        const body = await request.json();
        lookups.push(body.thread_ids);
        const candidates = new Map<string, ReturnType<typeof thread>>();
        for (const item of [...coordinators, ...pinnedThreads])
          candidates.set(item.thread_id, item);
        return json({
          threads: [...candidates.values()]
            .filter((item) => body.thread_ids.includes(item.thread_id))
            .map(withWorkerCount),
        });
      }
      if (request.method !== "GET") {
        writes.push(request.clone());
        if (url.pathname.endsWith("/metadata")) {
          const id = decodeURIComponent(url.pathname.split("/")[3]);
          const body = await request.json();
          let item = [
            ...pinnedThreads,
            ...starredThreads,
            ...coordinators,
            ...workerThreads,
            ...recentThreads,
          ].find((entry) => entry.thread_id === id);
          if (!item && body.patch && "pinned" in body.patch) {
            item = thread(id);
            pinnedThreads.push(item);
          }
          if (item) {
            Object.assign(item, body.patch);
            if ("pinned" in body.patch) {
              item.pinned_at = body.patch.pinned
                ? new Date().toISOString()
                : null;
              if (
                body.patch.pinned &&
                !pinnedThreads.some((entry) => entry.thread_id === id)
              )
                pinnedThreads.push(item);
            }
            item.metadata_version++;
            return json(withWorkerCount(item));
          }
        }
        if (url.pathname.endsWith("/coordinator")) {
          if (failSave)
            return json(
              { error: { message: "Coordinator update failed" } },
              500,
            );
          const id = decodeURIComponent(url.pathname.split("/")[3]);
          let owner = coordinators.find((item) => item.thread_id === id);
          if (!owner) {
            owner = { ...thread(id), role: "coordinator", auto_followup: true };
            coordinators.push(owner);
          }
          if (request.method === "PATCH")
            owner.auto_followup = (await request.json()).auto_followup;
          return json(owner);
        }
        if (request.method === "PUT") {
          if (failSave)
            return json(
              {
                error: { message: "Invalid server directory", code: "invalid" },
              },
              400,
            );
          return json({ source_digest: "saved" });
        }
        if (url.pathname.endsWith("configuration-preview"))
          return json({
            configuration: {
              agent_source: { id: "agent-main" },
              environment_profile_id: "environment-native",
            },
            provenance: {},
          });
        return json(thread("created"));
      }
      if (url.pathname === "/api/projects") return json(projects);
      const owner = coordinators.find(
        (item) =>
          url.pathname === `/api/threads/${encodeURIComponent(item.thread_id)}`,
      );
      if (owner)
        return json({ thread: withWorkerCount(owner), deferred_requests: [] });
      if (url.pathname === "/api/setup")
        return json({ suggested_project_path: cwd });
      if (url.pathname === "/api/status")
        return json({ features: { host_files: false } });
      if (url.pathname === "/api/configuration/sources")
        return json({ sources: [] });
      if (url.pathname === "/api/selectors")
        return json({
          agents: [],
          environments: [],
        });
      const activeThread = activeThreads.find(
        (item) =>
          url.pathname === `/api/threads/${encodeURIComponent(item.thread_id)}`,
      );
      if (activeThread) return json({ thread: activeThread });
      const worker = workerThreads.find(
        (item) => url.pathname === `/api/threads/${item.thread_id}`,
      );
      if (worker) return json({ thread: worker });
      const pinnedThread = pinnedThreads.find(
        (item) =>
          url.pathname === `/api/threads/${encodeURIComponent(item.thread_id)}`,
      );
      if (pinnedThread)
        return json({
          thread: withWorkerCount(pinnedThread),
          deferred_requests: [],
        });
      if (url.pathname === "/api/threads/selected-old")
        return json({ thread: thread("selected-old") });
      if (url.pathname === "/api/threads/activity") {
        if (url.searchParams.get("pinned") === "true") {
          if (pausePinned) await pausePinned;
          const allPinned = new Map<string, ReturnType<typeof thread>>();
          for (const item of [
            ...pinnedThreads,
            ...starredThreads,
            ...coordinators,
            ...activeThreads,
            ...recentThreads,
          ]) {
            if (item.pinned && !item.archived)
              allPinned.set(item.thread_id, item);
          }
          const rows = [...allPinned.values()]
            .filter((item) => !offPageOwners.has(item.thread_id))
            .sort((left, right) => {
              const a = left.pinned_at ?? left.touched_at ?? "";
              const b = right.pinned_at ?? right.touched_at ?? "";
              return (
                b.localeCompare(a) ||
                right.thread_id.localeCompare(left.thread_id)
              );
            });
          const activePinnedWorkers =
            url.searchParams.get("include_active") === "true"
              ? workerThreads.filter(
                  (item) =>
                    !item.archived &&
                    item.root_activity.state !== "inactive" &&
                    !!item.coordinator_thread_id &&
                    allPinned.has(item.coordinator_thread_id),
                )
              : [];
          return json({
            rows: rows.map((item) => ({
              ...metadataRows[item.thread_id],
              thread: withWorkerCount(item),
              project_name:
                projects.find(
                  (p) => p.project_id === item.configuration.project_id,
                )?.name ?? "No project",
            })),
            active_rows: activePinnedWorkers.map((item) => ({
              thread: item,
              project_name:
                projects.find(
                  (p) => p.project_id === item.configuration.project_id,
                )?.name ?? "No project",
            })),
            next_cursor: null,
            total: allPinned.size,
          });
        }
        activity.push(url);
        if (url.searchParams.get("include_pending") === "true")
          return json(statusPage(url.searchParams.has("cursor")));
        if (
          url.searchParams.get("limit") === "30" &&
          url.searchParams.get("include_active") === "true" &&
          !url.searchParams.has("coordinator_thread_id")
        ) {
          if (failMore)
            return json({ error: { message: "Recent list unavailable" } }, 503);
          const project = url.searchParams.get("project_id");
          const pinnedFilter = url.searchParams.get("pinned");
          const scoped = (item: ReturnType<typeof thread>) =>
            !item.archived &&
            (pinnedFilter === "false" ? !item.pinned : true) &&
            (!project || item.configuration.project_id === project);
          const active = activeThreads.filter(scoped);
          const rows = recentThreads.filter(
            (item) =>
              scoped(item) &&
              !active.some((other) => other.thread_id === item.thread_id),
          );
          const offset = Number(
            url.searchParams.get("cursor")?.split("-").at(-1) ?? 0,
          );
          return json({
            rows: rows.slice(offset, offset + 1).map((item) => ({
              ...metadataRows[item.thread_id],
              thread: withWorkerCount(item),
              project_name: projects.find(
                (p) => p.project_id === item.configuration.project_id,
              )?.name,
            })),
            active_rows: offset
              ? []
              : active.map((item) => ({ thread: withWorkerCount(item) })),
            next_cursor:
              offset + 1 < rows.length ? `recent-${offset + 1}` : null,
            total: rows.length + active.length,
          });
        }
        if (url.searchParams.get("query"))
          return json(
            workerThreads.length
              ? {
                  rows: workerThreads.map((item) => ({
                    thread: item,
                    project_name: "One",
                  })),
                  next_cursor: null,
                  total: workerThreads.length,
                }
              : page(["Global match"], null, "project-two"),
          );
        if (url.searchParams.get("coordinator_thread_id")) {
          if (failMore)
            return json({ error: { message: "Workers unavailable" } }, 503);
          const offset = url.searchParams.get("cursor") ? 5 : 0;
          return json({
            rows: workerThreads
              .filter(
                (item) =>
                  item.coordinator_thread_id ===
                  url.searchParams.get("coordinator_thread_id"),
              )
              .slice(offset, offset + 5)
              .map((item) => ({
                ...metadataRows[item.thread_id],
                thread: item,
                project_name: "One",
              })),
            active_rows: workerThreads
              .filter(
                (item) =>
                  item.root_activity.state !== "inactive" &&
                  item.coordinator_thread_id ===
                    url.searchParams.get("coordinator_thread_id"),
              )
              .map((item) => ({ thread: item, project_name: "One" })),
            next_cursor:
              !offset && workerThreads.length > 5 ? "workers-next" : null,
            total: workerThreads.length,
          });
        }
        if (url.searchParams.get("cursor")) {
          request.signal.addEventListener("abort", () => {
            pageAborted = true;
          });
          if (pauseMore) await pauseMore;
          if (failMore)
            return json(
              { error: { message: "Page temporarily unavailable" } },
              503,
            );
          const result = page(["Older one", "Older two"]);
          return json(result);
        }
        if (url.searchParams.get("project_id") === "project-one") {
          if (pauseActivity) await pauseActivity;
          const result = page(
            [recentTitle, "Recent 2", "Recent 3", "Recent 4", "Recent 5"],
            "one-next",
          );
          result.active_rows = result.active_rows.filter(
            ({ thread }) => thread.role !== "worker",
          );
          for (const lead of coordinators) {
            if (lead.pinned) continue;
            const active_worker_count = activeThreads.filter(
              (worker) => worker.coordinator_thread_id === lead.thread_id,
            ).length;
            if (active_worker_count || lead.root_activity.state !== "inactive")
              result.active_rows.push({
                thread: withWorkerCount(lead),
                project_name: "One",
                active_worker_count,
              });
          }
          result.total +=
            result.starred_rows.length +
            result.active_rows.filter(
              ({ thread }) => !thread.archived && thread.role !== "coordinator",
            ).length +
            coordinators.filter((lead) => !lead.archived && !lead.pinned)
              .length;
          result.rows = coordinators
            .filter(
              (item) =>
                !item.archived &&
                !item.pinned &&
                !offPageOwners.has(item.thread_id) &&
                !result.active_rows.some(
                  ({ thread }) => thread.thread_id === item.thread_id,
                ),
            )
            .map((item) => ({
              thread: withWorkerCount(item),
              project_name: "One",
            }))
            .concat(
              result.rows.filter(
                (row) =>
                  !coordinators.some(
                    (item) => item.thread_id === row.thread.thread_id,
                  ),
              ),
            );
          return json(result);
        }
        if (url.searchParams.get("project_id") === "project-two")
          return json(page(["Other project"], null, "project-two"));
        if (url.searchParams.get("project_scope") === "unavailable")
          return json(page(["Missing project task"], null, "project-missing"));
        return json(page(["Projectless task"], null, null));
      }
      throw new Error(`Unexpected request: ${request.method} ${url}`);
    }),
  );
  queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
});
const transports: ReturnType<typeof createTransport>[] = [];
function testTransport() {
  const transport = createTransport("test", () => {});
  transports.push(transport);
  return transport;
}
const elementFromPoint = document.elementFromPoint;
afterEach(async () => {
  Object.defineProperty(document, "elementFromPoint", {
    configurable: true,
    value: elementFromPoint,
  });
  cleanup();
  for (const transport of transports.splice(0)) transport.close();
  await i18n.changeLanguage("en");
  queryClient.clear();
  vi.unstubAllGlobals();
});
const sidebarRefreshFailed =
  "Some sidebar items couldn't be refreshed. Existing items are kept.";

function LiveNavigation() {
  useLiveWorkbench({ display_name: "Test", color: "#000000" }, false, () => {});
  return <ConversationNavigation />;
}
function Location() {
  const location = useLocation();
  return (
    <output aria-label="Current route">
      {location.pathname}
      {location.search}
    </output>
  );
}
function TrackDraft({ draft }: { draft: ThreadDraft }) {
  useTrackUnsent("old-draft", draft);
  return null;
}
function mount(
  path = "/",
  live = false,
  results: ResultTracker | null = null,
  draft?: ThreadDraft,
  disconnected = false,
  guest = false,
) {
  const transport = testTransport();
  return render(
    <QueryClientProvider client={queryClient}>
      <TransportContext
        value={guest ? { ...transport, shareId: "shared" } : transport}
      >
        <MemoryRouter initialEntries={[path]}>
          <ResultsContext value={results}>
            <UnsentProvider>
              {draft && <TrackDraft draft={draft} />}
              <ConnectivityContext value={disconnected ? checking : null}>
                <ChatSearchProvider>
                  {live ? <LiveNavigation /> : <ConversationNavigation />}
                </ChatSearchProvider>
              </ConnectivityContext>
            </UnsentProvider>
          </ResultsContext>
          <Location />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
}
const groupNames = () =>
  [...document.querySelectorAll("[data-project-key]")].map((element) =>
    element.getAttribute("aria-label"),
  );

it("keeps the sidebar stable while the only unsent draft is in Bot", async () => {
  unsentDrafts = [
    {
      thread_id: BOT_THREAD_ID,
      draft_id: "bot-draft",
      unsent_since: "2026-09-21T10:00:00Z",
    },
  ];
  mount("/bot");
  await waitFor(() =>
    expect(queryClient.getQueryData(["unsent-drafts"])).toEqual(unsentDrafts),
  );
  expect(screen.queryByRole("link", { name: /^Drafts/ })).toBeNull();
  fireEvent.click(screen.getByRole("link", { name: "New" }));
  expect(
    await screen.findByRole("link", { name: /^Drafts\s*1$/ }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("link", { name: /^Bot/ }));
  expect(screen.queryByRole("link", { name: /^Drafts/ })).toBeNull();
});

it("lazily fetches five rows per expanded project and preserves each page through collapse and global search", async () => {
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  await screen.findByText("Recent 5");
  expect(activity).toHaveLength(1);
  expect(activity[0].searchParams.get("limit")).toBe("5");
  expect(
    within(screen.getByRole("region", { name: "One" })).queryAllByRole(
      "heading",
    ),
  ).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Two" }));
  await screen.findByText("Other project");
  fireEvent.click(
    screen.getByRole("button", { name: "Show more chats in One" }),
  );
  await screen.findByText("Older two");
  expect(
    activity.filter(
      (url) => url.searchParams.get("project_id") === "project-two",
    ),
  ).toHaveLength(1);
  expect(activity.at(-1)?.searchParams.get("cursor")).toBe("one-next");
  fireEvent.click(screen.getByRole("button", { name: "One" }));
  expect(screen.queryByRole("link", { name: "Older two" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "One" }));
  expect(screen.getByRole("link", { name: "Older two" })).toBeTruthy();
  const calls = activity.length;
  if (!screen.queryByRole("searchbox"))
    fireEvent.click(screen.getByRole("button", { name: "Search chats" }));
  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "match" },
  });
  await screen.findByText("Global match");
  expect(activity).toHaveLength(calls + 1);
  expect(activity.at(-1)?.searchParams.has("project_id")).toBe(false);
  expect(screen.queryByRole("button", { name: "One" })).toBeNull();
  if (!screen.queryByRole("searchbox"))
    fireEvent.click(screen.getByRole("button", { name: "Search chats" }));
  fireEvent.click(screen.getByRole("button", { name: "Close search" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("link", { name: "Older two" })).toBeTruthy();
  expect(activity).toHaveLength(calls + 1);
});

it("locates a deep-linked selected row without fetching preceding pages and preserves explicit collapse", async () => {
  mount("/threads/selected-old");
  await screen.findByText("Recent 5");
  expect(
    screen
      .getByRole("link", { name: "selected-old" })
      .getAttribute("aria-current"),
  ).toBe("page");
  expect(screen.queryByText("Selected chat - outside this page")).toBeNull();
  expect(activity).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "One" }));
  await act(() =>
    queryClient.invalidateQueries({ queryKey: ["thread", "selected-old"] }),
  );
  expect(
    screen.getByRole("button", { name: "One" }).getAttribute("aria-expanded"),
  ).toBe("false");
});

it("keeps failed pagination local, retries it, and queries projectless and unavailable groups explicitly", async () => {
  expectWarning("Sidebar read failed");
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  await screen.findByText("Recent 5");
  failMore = true;
  fireEvent.click(
    screen.getByRole("button", { name: "Show more chats in One" }),
  );
  await screen.findByText("Couldn't load more items.");
  expect(screen.getByText("Recent 5")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Two" }));
  await screen.findByText("Other project");
  failMore = false;
  fireEvent.click(
    screen.getByRole("button", { name: "Show more chats in One" }),
  );
  await screen.findByText("Older two");
  fireEvent.click(screen.getByRole("button", { name: "Without a project" }));
  await screen.findByText("Projectless task");
  expect(activity.at(-1)?.searchParams.get("project_scope")).toBe(
    "projectless",
  );
  fireEvent.click(screen.getByRole("button", { name: "Unavailable projects" }));
  await screen.findByText("Missing project task");
  expect(activity.at(-1)?.searchParams.get("project_scope")).toBe(
    "unavailable",
  );
  expect(
    activity.every(
      (url) => url.searchParams.get("include_archived") === "false",
    ),
  ).toBe(true);
  expect(
    screen.queryByRole("checkbox", { name: "Include archived" }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "New chat" })).toBeNull();
});

it("reorders whole project groups with keyboard, cancels preview, and persists only in this browser", async () => {
  const first = mount();
  const handle = await screen.findByRole("button", { name: "One" });
  handle.focus();
  fireEvent.keyDown(handle, { key: " ", altKey: true });
  fireEvent.keyDown(handle, { key: "ArrowDown" });
  expect(document.activeElement).toBe(handle);
  expect(groupNames()).toEqual(["Two", "One"]);
  fireEvent.keyDown(handle, { key: "Escape" });
  expect(groupNames()).toEqual(["One", "Two"]);
  expect(localStorage.getItem("a13n-harness-ui.project-order")).toBeNull();
  fireEvent.keyDown(handle, { key: " ", altKey: true });
  fireEvent.keyDown(handle, { key: "ArrowDown" });
  fireEvent.keyDown(handle, { key: "Enter" });
  expect(
    JSON.parse(localStorage.getItem("a13n-harness-ui.project-order")!),
  ).toEqual(["project-two", "project-one"]);
  expect(writes).toHaveLength(0);
  first.unmount();
  mount();
  await screen.findByRole("button", { name: "One" });
  expect(groupNames()).toEqual(["Two", "One"]);
});

it("uses the existing validated source publication to add a project without creating a thread", async () => {
  mount();
  fireEvent.click(screen.getByRole("button", { name: "Add project" }));
  const dialog = await screen.findByRole("dialog");
  expect(
    within(dialog).queryByRole("combobox", { name: "Default directory" }),
  ).toBeNull();
  fireEvent.change(
    within(dialog).getByRole("textbox", { name: "Project name" }),
    { target: { value: "Example: workspace" } },
  );
  const addFolder = within(dialog).getByRole("button", {
    name: "Add directory",
  });
  await waitFor(() => expect(addFolder).toHaveProperty("disabled", false));
  fireEvent.click(addFolder);
  const folder = within(dialog).getByRole("textbox", {
    name: "Server directory",
  });
  fireEvent.change(folder, { target: { value: "/srv/my project" } });
  fireEvent.keyDown(folder, { key: "Enter" });
  expect(
    within(dialog).getByRole("combobox", { name: "Default directory" })
      .textContent,
  ).toContain("/srv/my project");
  failSave = true;
  fireEvent.click(within(dialog).getByRole("button", { name: "Add project" }));
  await screen.findByText("Invalid server directory");
  expect(
    (
      within(dialog).getByRole("textbox", {
        name: "Project name",
      }) as HTMLInputElement
    ).value,
  ).toBe("Example: workspace");
  failSave = false;
  fireEvent.click(within(dialog).getByRole("button", { name: "Add project" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(writes).toHaveLength(2);
  expect(
    writes.every(
      (request) =>
        request.method === "PUT" &&
        decodeURIComponent(new URL(request.url).pathname).startsWith(
          "/api/configuration/sources/projects/",
        ),
    ),
  ).toBe(true);
  expect(writes[0].url).toBe(writes[1].url);
  const document = parse((await writes[1].json()).content);
  expect(document).toMatchObject({
    kind: "project",
    name: "Example: workspace",
    roots: [{ path: "/srv/my project" }],
    defaults: {},
  });
  expect(document.position).toBeUndefined();
});

it("captures pointer drags on the stable scroller and never turns a click into a move", async () => {
  mount();
  const handle = await screen.findByRole("button", { name: "One" });
  const scroller = document.querySelector<HTMLElement>(
    "[data-project-scroll]",
  )!;
  scroller.setPointerCapture = vi.fn();
  scroller.getBoundingClientRect = () =>
    ({
      left: 0,
      top: 0,
      right: 220,
      bottom: 800,
      width: 220,
      height: 800,
    }) as DOMRect;
  const target = document.querySelector<HTMLElement>(
    '[data-project-key="project-two"]',
  )!;
  target.getBoundingClientRect = () =>
    ({
      left: 0,
      top: 40,
      right: 220,
      bottom: 120,
      width: 220,
      height: 80,
    }) as DOMRect;
  Object.defineProperty(document, "elementFromPoint", {
    configurable: true,
    value: () => target,
  });
  const point = (
    element: HTMLElement,
    kind: "pointerDown" | "pointerMove" | "pointerUp",
    x: number,
    y: number,
    buttons = kind === "pointerUp" ? 0 : 1,
  ) => {
    const event = new MouseEvent(
      kind.replace(/[A-Z]/, (letter) => letter.toLowerCase()),
      {
        bubbles: true,
        button: 0,
        buttons,
        clientX: x,
        clientY: y,
      },
    );
    Object.defineProperty(event, "pointerId", { value: 1 });
    fireEvent(element, event);
  };
  point(handle, "pointerDown", 10, 10);
  point(scroller, "pointerMove", 12, 11);
  point(scroller, "pointerUp", 12, 11);
  expect(localStorage.getItem("a13n-harness-ui.project-order")).toBeNull();
  const initialExpanded = handle.getAttribute("aria-expanded");
  fireEvent.click(handle);
  expect(handle.getAttribute("aria-expanded")).not.toBe(initialExpanded);
  const expandedBeforeDrag = handle.getAttribute("aria-expanded");
  // A press released outside the scroller must not start a later hover drag.
  point(handle, "pointerDown", 10, 10);
  point(scroller, "pointerMove", 50, 100, 0);
  expect(groupNames()).toEqual(["One", "Two"]);
  expect(scroller.setPointerCapture).not.toHaveBeenCalled();
  point(handle, "pointerDown", 10, 10);
  expect(scroller.setPointerCapture).not.toHaveBeenCalled();
  point(scroller, "pointerMove", 50, 100);
  expect(scroller.setPointerCapture).toHaveBeenCalledWith(1);
  // The list stays still under the pointer; commit exactly once on release.
  expect(groupNames()).toEqual(["One", "Two"]);
  point(scroller, "pointerUp", 50, 100);
  expect(groupNames()).toEqual(["Two", "One"]);
  fireEvent.click(handle, { detail: 1 });
  expect(handle.getAttribute("aria-expanded")).toBe(expandedBeforeDrag);
  expect(screen.queryByRole("button", { name: "Reorder One" })).toBeNull();
  expect(
    JSON.parse(localStorage.getItem("a13n-harness-ui.project-order")!),
  ).toEqual(["project-two", "project-one"]);
  expect(writes).toHaveLength(0);
});

it("does not cancel an in-flight Show more when a summary event refreshes navigation", async () => {
  mount("/", true);
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  await screen.findByText("Recent 5");
  let release!: () => void;
  pauseMore = new Promise<void>((resolve) => {
    release = resolve;
  });
  fireEvent.click(
    screen.getByRole("button", { name: "Show more chats in One" }),
  );
  await waitFor(() =>
    expect(activity.at(-1)?.searchParams.get("cursor")).toBe("one-next"),
  );
  recentTitle = "Renamed during pagination";
  act(() => {
    vi.mocked(watchSummary).mock.calls.at(-1)![1]();
    vi.mocked(watchSummary).mock.calls.at(-1)![1]();
  });
  expect(pageAborted).toBe(false);
  await act(async () => release());
  await screen.findByText("Older two");
  await screen.findByText("Renamed during pagination");
  expect(screen.queryByText("Recent 1")).toBeNull();
  expect(screen.getByText("Older two")).toBeTruthy();
  expect(activity).toHaveLength(4); // first + next, then one coalesced two-page refresh
  expect(pageAborted).toBe(false);
});

it("keeps rows, title and DOM identity across a failed background refresh", async () => {
  expectWarning("Sidebar read failed");
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  const original = await screen.findByRole("link", { name: "Recent 1" });
  const scroller = document.querySelector<HTMLElement>(
    "[data-project-scroll]",
  )!;
  scroller.scrollTop = 40;
  const originalFetch = vi.mocked(fetch).getMockImplementation()!;
  let release!: () => void;
  const pause = new Promise<void>((resolve) => {
    release = resolve;
  });
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input as Request;
    if (request.url.includes("/api/threads/activity")) {
      await pause;
      return json({ error: { message: "Archive filter unavailable" } }, 503);
    }
    return originalFetch(input, init);
  });
  act(() => {
    void queryClient.invalidateQueries({ queryKey: ["threads"] });
  });
  expect(screen.getByRole("link", { name: "Recent 1" })).toBe(original);
  expect(screen.queryByLabelText("Loading chats")).toBeNull();
  expect(screen.getByRole("button", { name: "One" }).textContent).toBe("One");
  expect(scroller.scrollTop).toBe(40);
  await act(async () => release());
  await screen.findByText(sidebarRefreshFailed);
  expect(screen.getByRole("link", { name: "Recent 1" })).toBe(original);
});

it("never mixes archived rows into ordinary navigation", async () => {
  const originalFetch = vi.mocked(fetch).getMockImplementation()!;
  let pause: Promise<void> | null = null;
  let release!: () => void;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input as Request;
    if (request.url.includes("/api/threads/activity")) {
      if (pause) await pause;
      return json({
        rows: [
          { thread: thread("Active") },
          { thread: { ...thread("Archived"), archived: true } },
        ],
        next_cursor: null,
      });
    }
    return originalFetch(input, init);
  });
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  await screen.findByRole("link", { name: "Active" });
  expect(screen.queryByRole("link", { name: /^Archived/ })).toBeNull();
  const active = screen.getByRole("link", { name: "Active" });
  pause = new Promise<void>((resolve) => {
    release = resolve;
  });
  act(() => {
    void queryClient.invalidateQueries({ queryKey: ["threads"] });
  });
  expect(screen.queryByRole("link", { name: /^Archived/ })).toBeNull();
  expect(screen.getByRole("link", { name: "Active" })).toBe(active);
  await act(async () => release());
});

it("pins off-page unread results, counts collapsed groups, and keeps running dots independent of archive and pagination", async () => {
  const results = new ResultTracker(testTransport());
  vi.spyOn(results, "invalidate").mockImplementation(() => {});
  const completion = {
    version: 1,
    run_id: "run-done",
    continuation_id: "a".repeat(64),
    completed_at: "2026-09-16T00:00:00Z",
  };
  const unread = {
    ...thread("Off-page result"),
    completion,
  } as Schema<"ThreadSummary">;
  const running = {
    ...thread("Running result"),
    root_activity: { state: "running", run_id: "run-next" },
    completion,
  } as Schema<"ThreadSummary">;
  const archived = {
    ...thread("Archived result"),
    archived: true,
    completion,
  } as Schema<"ThreadSummary">;
  activeThreads = [
    {
      ...thread("Running result"),
      ...{ completion },
      root_activity: { state: "running" },
    },
  ];
  for (const item of [unread, running, archived]) {
    results.observe({ ...item, unread: true, read_state_version: 1 });
  }
  mount("/", false, results);
  const group = await screen.findByRole("region", { name: "One" });
  expect(within(group).getByLabelText("2 chats with new results")).toBeTruthy();
  expect(
    within(group).queryByRole("link", { name: /Off-page result/ }),
  ).toBeNull();
  fireEvent.click(
    within(group).getByRole("button", { name: /^One/, expanded: false }),
  );
  await screen.findByText("Recent 5");
  // Active, then unread, then read history, with no bucket captions.
  expect(within(group).queryAllByRole("heading")).toEqual([]);
  const rowIndex = (name: RegExp) =>
    within(group)
      .getAllByRole("link")
      .findIndex((link) => name.test(link.textContent ?? ""));
  expect(rowIndex(/^Running result/)).toBe(0);
  expect(rowIndex(/^Off-page result/)).toBe(1);
  expect(rowIndex(/^Recent 5/)).toBeGreaterThan(1);
  expect(
    within(group).getAllByRole("img", { name: "New result" }),
  ).toHaveLength(2);
  expect(within(group).queryByText("Archived result")).toBeNull();
  expect(
    within(group).getAllByRole("link", { name: /Off-page result/ }),
  ).toHaveLength(1);
  expect(activity).toHaveLength(1);
  expect(activity[0].searchParams.get("cursor")).toBeNull();
  const otherProject = {
    ...thread("Other project result", "project-two"),
    completion,
  } as Schema<"ThreadSummary">;
  await act(async () => {
    results.observe({ ...otherProject, unread: true, read_state_version: 1 });
  });
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    within(group).getByRole("button", { name: "Actions for One" }),
  );
  await user.click(
    await screen.findByRole("menuitem", {
      name: "Mark all results read in One",
    }),
  );
  await waitFor(() => expect(results.isUnread(unread.thread_id)).toBe(false));
  expect(results.isUnread(running.thread_id)).toBe(false);
  expect(results.isUnread(archived.thread_id)).toBe(true);
  expect(results.isUnread(otherProject.thread_id)).toBe(true);
  expect(
    within(group).queryByRole("link", { name: /Off-page result/ }),
  ).toBeNull();
  expect(within(group).queryByLabelText(/chats with new results/)).toBeNull();
  expect(rowIndex(/^Running result/)).toBe(0);
  expect(within(group).queryAllByRole("img", { name: "New result" })).toEqual(
    [],
  );
  activeThreads = [];
  await act(() => queryClient.invalidateQueries({ queryKey: ["threads"] }));
  await waitFor(() => expect(rowIndex(/^Running result/)).not.toBe(0));
  expect(writes).toEqual([]);
  vi.restoreAllMocks();
});

it("keeps workers collapsed on direct navigation and pages them separately from ordinary Running and Recent", async () => {
  coordinators = [
    { ...thread("coordinator-one"), role: "coordinator", auto_followup: true },
  ];
  workerThreads = Array.from({ length: 7 }, (_, index) => ({
    ...thread(`worker-${index + 1}`),
    coordinator_thread_id: "coordinator-one",
    role: "worker",
  }));
  workerThreads[0].root_activity.state = "running";
  activeThreads = [
    { ...thread("ordinary-running"), root_activity: { state: "running" } },
    workerThreads[0],
  ];
  mount("/threads/worker-7");
  await screen.findByRole("link", { name: /coordinator-one/ });
  await screen.findByRole("link", { name: /ordinary-running/ });
  expect(screen.getByRole("link", { name: /ordinary-running/ })).toBeTruthy();
  expect(screen.queryByRole("link", { name: /worker-/ })).toBeNull();
  expect(
    activity.filter((url) => url.searchParams.has("coordinator_thread_id")),
  ).toHaveLength(0);
  expect(
    activity
      .find((url) => url.searchParams.get("project_id") === "project-one")
      ?.searchParams.get("independent_only"),
  ).toBe("true");
  const route = screen.getByLabelText("Current route");
  fireEvent.click(
    screen.getByRole("button", { name: "Expand workers for coordinator-one" }),
  );
  await screen.findByRole("link", { name: /worker-1/ });
  expect(screen.getAllByRole("link", { name: /worker-1/ })).toHaveLength(1);
  expect(screen.getByRole("link", { name: "worker-7" })).toBeTruthy();
  expect(route.textContent).toBe("/threads/worker-7");
  const request = activity.find((url) =>
    url.searchParams.has("coordinator_thread_id"),
  )!;
  expect(request.searchParams.get("coordinator_thread_id")).toBe(
    "coordinator-one",
  );
  expect(request.searchParams.get("limit")).toBe("5");
  fireEvent.click(screen.getByRole("button", { name: "More workers" }));
  await screen.findByRole("link", { name: "worker-6" });
  fireEvent.click(screen.getByRole("link", { name: /coordinator-one/ }));
  expect(route.textContent).toBe("/threads/coordinator-one");
  expect(
    screen
      .getByRole("button", { name: "Collapse workers for coordinator-one" })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  fireEvent.click(
    screen.getByRole("button", {
      name: "Collapse workers for coordinator-one",
    }),
  );
  expect(screen.queryByRole("link", { name: /worker-/ })).toBeNull();
  expect(screen.getByRole("link", { name: /ordinary-running/ })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Recent 1" })).toBeTruthy();
  expect(writes).toHaveLength(0);
});

it.each([false, true])(
  "anchors an off-page selected worker's owner (archived=%s)",
  async (archived) => {
    coordinators = [
      { ...thread("Off-page owner"), role: "coordinator", archived },
    ];
    offPageOwners.add("Off-page owner");
    workerThreads = [
      {
        ...thread("selected-worker"),
        role: "worker",
        coordinator_thread_id: "Off-page owner",
      },
    ];
    mount("/threads/selected-worker");
    await screen.findByRole("link", { name: /Off-page owner.*Coordinator/ });
    expect(lookups.some((ids) => ids.includes("Off-page owner"))).toBe(true);
    expect(screen.queryByRole("link", { name: "selected-worker" })).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "Expand workers for Off-page owner" }),
    );
    await screen.findByRole("link", { name: "selected-worker" });
  },
);

it("keeps loaded workers mounted and retries their failed refresh at the top of navigation", async () => {
  expectWarning("Sidebar read failed");
  coordinators = [
    { ...thread("coordinator-one"), role: "coordinator", auto_followup: true },
  ];
  workerThreads = [
    {
      ...thread("worker"),
      role: "worker",
      coordinator_thread_id: "coordinator-one",
    },
  ];
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Expand workers for coordinator-one",
    }),
  );
  const workers = screen.getByLabelText("Workers for coordinator-one");
  await within(workers).findByRole("link", { name: "worker" });
  failMore = true;
  await act(() => queryClient.invalidateQueries({ queryKey: ["threads"] }));
  await screen.findByText(sidebarRefreshFailed);
  expect(within(workers).queryByRole("button", { name: "Retry" })).toBeNull();
  failMore = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() =>
    expect(screen.queryByText(sidebarRefreshFailed)).toBeNull(),
  );
  expect(within(workers).getByRole("link", { name: "worker" })).toBeTruthy();
});

it("finds workers through ordinary global search without expanding the Coordinator", async () => {
  coordinators = [
    { ...thread("coordinator-one"), role: "coordinator", auto_followup: true },
  ];
  workerThreads = [
    {
      ...thread("search-worker"),
      role: "worker",
      coordinator_thread_id: "coordinator-one",
    },
  ];
  mount();
  if (!screen.queryByRole("searchbox"))
    fireEvent.click(screen.getByRole("button", { name: "Search chats" }));
  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "worker" },
  });
  await screen.findByRole("link", { name: "search-worker" });
  expect(screen.getByText("One - Coordinator worker")).toBeTruthy();
  const request = activity.find(
    (url) => url.searchParams.get("query") === "worker",
  )!;
  expect(request.searchParams.has("coordinator_thread_id")).toBe(false);
  expect(request.searchParams.get("independent_only")).toBe("false");
});

it("renders multiple Coordinators with disjoint workers and independent follow-up", async () => {
  coordinators = ["alpha", "beta"].map((id) => ({
    ...thread(id),
    role: "coordinator",
    auto_followup: true,
  }));
  workerThreads = ["alpha", "beta"].map((id) => ({
    ...thread(`${id}-worker`),
    role: "worker",
    coordinator_thread_id: id,
  }));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  for (const id of ["alpha", "beta"]) {
    fireEvent.click(
      await screen.findByRole("button", { name: `Expand workers for ${id}` }),
    );
    await within(screen.getByLabelText(`Workers for ${id}`)).findByRole(
      "link",
      { name: `${id}-worker` },
    );
  }
  expect(
    within(screen.getByLabelText("Workers for alpha")).queryByText(
      "beta-worker",
    ),
  ).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for alpha" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Pause follow-ups" }),
  );
  await waitFor(() => expect(coordinators[0].auto_followup).toBe(false));
  expect(coordinators[1].auto_followup).toBe(true);
  expect(await writes[0].json()).toEqual({ auto_followup: false });
  expect(screen.getByRole("link", { name: /alpha.*Coordinator/ })).toBeTruthy();
});

it("does not offer promotion to workers or running chats", async () => {
  coordinators = [{ ...thread("owner"), role: "coordinator" }];
  workerThreads = [
    { ...thread("worker"), role: "worker", coordinator_thread_id: "owner" },
  ];
  activeThreads = [{ ...thread("busy"), root_activity: { state: "running" } }];
  mount("/threads/worker");
  fireEvent.click(
    await screen.findByRole("button", { name: "Expand workers for owner" }),
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "Actions for worker" }),
  );
  expect(
    screen.queryByRole("menuitem", { name: "Make Coordinator" }),
  ).toBeNull();
  await userEvent.keyboard("{Escape}");
  await userEvent.click(
    screen.getByRole("button", { name: "Actions for busy" }),
  );
  expect(
    (
      await screen.findByRole("menuitem", { name: "Make Coordinator" })
    ).getAttribute("aria-disabled"),
  ).toBe("true");
});

it("reports failed follow-up changes without hiding or changing the Coordinator", async () => {
  coordinators = [
    { ...thread("owner"), role: "coordinator", auto_followup: true },
  ];
  failSave = true;
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  await userEvent.click(
    await screen.findByRole("button", { name: "Actions for owner" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Pause follow-ups" }),
  );
  await screen.findByText("Coordinator update failed");
  expect(coordinators[0].auto_followup).toBe(true);
  expect(screen.getByRole("link", { name: /owner.*Coordinator/ })).toBeTruthy();
});

it("immediately hides an archived Coordinator with idle workers without redundant lookup and restores via menu", async () => {
  const lead = {
    ...thread("Coordinator lead"),
    role: "coordinator" as const,
    auto_followup: true,
  };
  const idleWorker = {
    ...thread("idle-worker"),
    role: "worker" as const,
    coordinator_thread_id: lead.thread_id,
  };
  coordinators = [lead];
  workerThreads = [idleWorker];
  const results = new ResultTracker(testTransport());
  vi.spyOn(results, "invalidate").mockImplementation(() => {});
  mount("/", false, results);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByRole("button", { name: "One" }));
  const group = screen.getByRole("region", { name: "One" });
  await within(group).findByRole("link", {
    name: /Coordinator lead.*Coordinator/,
  });
  lookups = [];
  await user.click(
    within(group).getByRole("button", { name: "Actions for Coordinator lead" }),
  );
  await user.click(
    await screen.findByRole("menuitem", { name: "Archive chat" }),
  );
  await waitFor(() =>
    expect(
      within(group).queryByRole("link", { name: /Coordinator lead/ }),
    ).toBeNull(),
  );
  expect(
    within(group).queryByRole("button", {
      name: "Actions for Coordinator lead",
    }),
  ).toBeNull();
  expect(lead.archived).toBe(true);
  expect(lookups).toEqual([]);

  // While an unarchived worker is actively running, the archived owner anchors in
  // Running, then disappears again once the worker settles.
  activeThreads = [{ ...idleWorker, root_activity: { state: "running" } }];
  await act(() => queryClient.invalidateQueries({ queryKey: ["threads"] }));
  await within(group).findByRole("link", {
    name: /Coordinator lead.*Coordinator.*Archived/,
  });
  activeThreads = [];
  await act(() => queryClient.invalidateQueries({ queryKey: ["threads"] }));
  await waitFor(() =>
    expect(
      within(group).queryByRole("link", { name: /Coordinator lead/ }),
    ).toBeNull(),
  );

  // Restoring from an anchored archived row brings the Coordinator back cleanly
  // and keeps it visible after the worker finishes.
  activeThreads = [{ ...idleWorker, root_activity: { state: "running" } }];
  await act(() => queryClient.invalidateQueries({ queryKey: ["threads"] }));
  await within(group).findByRole("link", {
    name: /Coordinator lead.*Coordinator.*Archived/,
  });
  await user.click(
    within(group).getByRole("button", { name: "Actions for Coordinator lead" }),
  );
  await user.click(
    await screen.findByRole("menuitem", { name: "Restore chat" }),
  );
  await waitFor(() => expect(lead.archived).toBe(false));
  activeThreads = [];
  await act(() => queryClient.invalidateQueries({ queryKey: ["threads"] }));
  await within(group).findByRole("link", {
    name: /Coordinator lead.*Coordinator/,
  });
  expect(
    within(group).getByRole("button", {
      name: "Expand workers for Coordinator lead",
    }),
  ).toBeTruthy();
  vi.restoreAllMocks();
});

it.each(["projects", "recent"])(
  "paginates visible roots in %s without counting workers",
  async (view) => {
    localStorage.setItem("a13n-harness-ui.navigation-view", view);
    const working = {
      ...thread("Working lead"),
      role: "coordinator" as const,
      unarchived_worker_count: 3,
    };
    const starred = ["First starred", "Second starred"].map((id) => ({
      thread: {
        ...thread(id),
        role: "coordinator" as const,
        starred: true,
        unarchived_worker_count: 1,
      },
    }));
    const unread = {
      ...thread("Unread chat"),
      unread: true,
      read_state_version: 1,
    };
    const results = new ResultTracker(testTransport());
    results.observe(unread as Schema<"ThreadSummary">);
    const original = fetch;
    const mocked = vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (
        url.pathname !== "/api/threads/activity" ||
        url.searchParams.get("pinned") !== "false"
      )
        return original(request);
      const rootsOnly = url.searchParams.get("independent_only") === "true";
      return json({
        active_rows: [{ thread: working, active_worker_count: 1 }],
        starred_rows: view === "projects" ? starred : [],
        rows: [{ thread: unread }, ...(view === "recent" ? starred : [])],
        total: rootsOnly ? 4 : 9,
        next_cursor: rootsOnly ? null : "workers-only",
      });
    });
    vi.stubGlobal("fetch", mocked);
    mount("/", false, results);
    if (view === "projects")
      fireEvent.click(await screen.findByRole("button", { name: /^One/ }));
    const group = await screen.findByRole("region", {
      name: view === "projects" ? "One" : "Recent chats",
    });
    await within(group).findByRole("link", {
      name: /Working lead.*1 worker active/,
    });
    expect(within(group).getAllByRole("link")).toHaveLength(4);
    expect(
      within(group).getByRole("button", {
        name: "Expand workers for Working lead",
      }),
    ).toBeTruthy();
    expect(
      within(group).queryByRole("button", { name: /Show more/ }),
    ).toBeNull();
  },
);

it.each([false, true])(
  "handles an unread root already shown beyond the Project cursor (older root=%s)",
  async (hasOlderRoot) => {
    const results = new ResultTracker(testTransport());
    const unread = {
      ...thread("Already visible"),
      unread: true,
      read_state_version: 1,
    };
    results.observe(unread as Schema<"ThreadSummary">);
    results.observe({
      ...unread,
      thread_id: "hidden-app",
      title: "Hidden App chat",
      app_id: "fixture",
      hidden: true,
    } as Schema<"ThreadSummary">);
    const cursors: (string | null)[] = [];
    const original = fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const url = new URL(request.url);
        if (
          url.pathname !== "/api/threads/activity" ||
          url.searchParams.get("project_id") !== "project-one"
        )
          return original(request);
        const cursor = url.searchParams.get("cursor");
        cursors.push(cursor);
        return json({
          rows: [
            {
              thread:
                cursor === "next"
                  ? unread
                  : thread(cursor === "older" ? "Older root" : "Recent root"),
            },
          ],
          total: hasOlderRoot ? 3 : 2,
          next_cursor: !cursor
            ? "next"
            : cursor === "next" && hasOlderRoot
              ? "older"
              : null,
        });
      }),
    );
    mount("/", false, results);
    fireEvent.click(await screen.findByRole("button", { name: /^One/ }));
    await screen.findByRole("link", { name: "Recent root" });
    expect(screen.getByRole("link", { name: /Already visible/ })).toBeTruthy();
    expect(screen.queryByRole("link", { name: /Hidden App chat/ })).toBeNull();
    if (hasOlderRoot) {
      fireEvent.click(
        screen.getByRole("button", { name: "Show more chats in One" }),
      );
      await screen.findByRole("link", { name: "Older root" });
      expect(cursors).toEqual([null, "next", "older"]);
      expect(
        screen.getAllByRole("link", { name: /Already visible/ }),
      ).toHaveLength(1);
    } else {
      expect(cursors).toEqual([null]);
    }
    expect(
      screen.queryByRole("button", { name: "Show more chats in One" }),
    ).toBeNull();
  },
);

it("keeps all project stars above ordinary recent rows across More and shared updates", async () => {
  starredThreads = Array.from({ length: 7 }, (_, index) => ({
    ...thread(`Reference ${index}`),
    starred: true,
    touched_at: `2025-12-${String(index + 1).padStart(2, "0")}T00:00:00Z`,
  }));
  starredThreads.push({
    ...thread("Other project star", "project-two"),
    starred: true,
  });
  activeThreads = [
    {
      ...thread("Running starred"),
      starred: true,
      root_activity: { state: "running" },
    },
  ];
  mount("/", true);
  const group = await screen.findByRole("region", { name: "One" });
  fireEvent.click(
    within(group).getByRole("button", { name: /^One/, expanded: false }),
  );
  await within(group).findByText("Reference 6");
  expect(within(group).queryByText("Reference 0")).toBeNull();
  const names = () =>
    within(group)
      .getAllByRole("link")
      .map((item) => item.querySelector("strong")!.textContent);
  expect(names()).toEqual([
    "Running starred",
    ...Array.from({ length: 5 }, (_, i) => `Reference ${6 - i}`),
  ]);
  fireEvent.click(
    within(group).getByRole("button", {
      name: "Show more chats in One",
    }),
  );
  expect(activity).toHaveLength(1);
  expect(names()).toEqual([
    "Running starred",
    ...Array.from({ length: 7 }, (_, i) => `Reference ${6 - i}`),
    "Recent 1",
    "Recent 2",
    "Recent 3",
    "Recent 4",
    "Recent 5",
  ]);
  expect(activity[0].searchParams.get("include_starred")).toBe("true");
  expect(within(group).queryByText("Other project star")).toBeNull();
  await userEvent.click(
    within(group).getByRole("button", {
      name: "Show more chats in One",
    }),
  );
  await within(group).findByText("Older two");
  expect(within(group).getAllByText("Reference 0")).toHaveLength(1);
  // Another browser changes the shared metadata. A summary hint refreshes the same list.
  starredThreads[0].archived = true;
  starredThreads[1].starred = false;
  await act(async () => {
    vi.mocked(watchSummary).mock.calls.at(-1)![1]({
      kind: "thread",
      thread_id: "Reference 0",
      epoch: "test",
      sequence: 1,
    });
  });
  await waitFor(() =>
    expect(within(group).queryByText("Reference 0")).toBeNull(),
  );
  expect(within(group).queryByText("Reference 1")).toBeNull();
  expect(within(group).getByText("Older two")).toBeTruthy();
});

it("moves a starred row only after its save and restores ordinary recency without navigation", async () => {
  starredThreads = [{ ...thread("Recent 3"), starred: true }];
  mount();
  const group = await screen.findByRole("region", { name: "One" });
  fireEvent.click(
    within(group).getByRole("button", { name: /^One/, expanded: false }),
  );
  const button = await within(group).findByRole("button", {
    name: "Actions for Recent 3",
  });
  expect(
    within(group).getByRole("img", { name: "Starred chat: Recent 3" }),
  ).toBeTruthy();
  expect(within(group).getAllByRole("link")[0].textContent).toContain(
    "Recent 3",
  );
  await userEvent.click(button);
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Unstar chat" }),
  );
  await waitFor(() =>
    expect(
      within(group).queryByRole("img", {
        name: "Starred chat: Recent 3",
      }),
    ).toBeNull(),
  );
  expect(within(group).getAllByRole("link")[0].textContent).toContain(
    "Recent 1",
  );
  expect(within(group).getAllByText("Recent 3")).toHaveLength(1);
  expect(screen.getByLabelText("Current route").textContent).toBe("/");
});

it("retains Coordinator summaries during delayed refresh and failed worker discovery without resetting expansion", async () => {
  expectWarning("Sidebar read failed");
  coordinators = [
    {
      ...thread("owner"),
      role: "coordinator",
      root_activity: { state: "running" },
    },
  ];
  activeThreads = ["worker-one", "worker-two"].map((id) => ({
    ...thread(id),
    role: "worker",
    coordinator_thread_id: "owner",
    root_activity: { state: "running" },
  }));
  // A deliberately incomplete disclosure snapshot.
  workerThreads = [activeThreads[0]];
  unsentDrafts = [
    {
      thread_id: "owner",
      draft_id: "draft-owner",
      unsent_since: "2026-09-21T10:00:00Z",
    },
  ];
  unsentThreads = coordinators;
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  const owner = await screen.findByRole("link", { name: /owner.*Running/ });
  const ownerRow = owner.closest<HTMLElement>("[data-nav-thread]")!;
  const summary = within(ownerRow)
    .getByLabelText("2 workers active")
    .closest("small")!;
  const spinner = within(ownerRow).getByTitle("Running").querySelector("svg");
  await within(ownerRow).findByRole("img", { name: "Draft - Unsent input" });
  fireEvent.click(
    screen.getByRole("button", { name: "Expand workers for owner" }),
  );
  await screen.findByRole("link", { name: /worker-one/ });
  expect(summary.textContent).toBe("2");

  let release!: () => void;
  pauseActivity = new Promise<void>((resolve) => {
    release = resolve;
  });
  failMore = true;
  let refresh!: Promise<void>;
  act(() => {
    refresh = queryClient.invalidateQueries({ queryKey: ["threads"] });
  });
  await screen.findByText(sidebarRefreshFailed);
  expect(
    screen
      .getByRole("button", { name: "Collapse workers for owner" })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  expect(summary.textContent).toBe("2");
  expect(within(ownerRow).getByTitle("Running").querySelector("svg")).toBe(
    spinner,
  );
  expect(screen.getByRole("link", { name: /owner.*Running/ })).toBe(owner);

  coordinators[0].root_activity.state = "inactive";
  activeThreads = activeThreads.slice(1);
  workerThreads = [];
  await act(async () => {
    release();
    await refresh;
  });
  await waitFor(() => expect(summary.textContent).toBe("1"));
  expect(summary.querySelector("svg")).toBeNull();
  expect(ownerRow.contains(summary)).toBe(true);
  fireEvent.click(
    screen.getByRole("button", { name: "Collapse workers for owner" }),
  );
  expect(summary.textContent).toBe("1");
  expect(screen.getByRole("link", { name: /owner.*1 worker active/ })).toBe(
    owner,
  );
});

it("keeps older history reachable when every loaded recent row becomes unread", async () => {
  const results = new ResultTracker(testTransport());
  vi.spyOn(results, "invalidate").mockImplementation(() => {});
  mount("/", false, results);
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  await screen.findByRole("link", { name: "Recent 5" });
  await act(async () => {
    for (let i = 1; i <= 5; i++) {
      const item = {
        ...thread(`Recent ${i}`),
        completion: {
          version: 1,
          run_id: `run-${i}`,
          continuation_id: "a".repeat(64),
          completed_at: "2026-09-16T00:00:00Z",
        },
      } as Schema<"ThreadSummary">;
      results.observe({ ...item, unread: true, read_state_version: 1 });
    }
  });
  expect(
    screen.getAllByRole("link", { name: /Recent \d.*New result/ }),
  ).toHaveLength(5);
  fireEvent.click(
    screen.getByRole("button", { name: "Show more chats in One" }),
  );
  await screen.findByRole("link", { name: "Older two" });
  vi.restoreAllMocks();
});

it("does not pin a Coordinator or inflate Project unread counts for worker completions", async () => {
  const activeOwner = {
    ...thread("active-owner"),
    role: "coordinator" as const,
    touched_at: "2026-09-10T00:00:00Z",
  };
  const archivedOwner = {
    ...thread("archived-owner"),
    role: "coordinator" as const,
    archived: true,
  };
  coordinators = [activeOwner, archivedOwner];
  const results = new ResultTracker(testTransport());
  vi.spyOn(results, "invalidate").mockImplementation(() => {});
  const completion = {
    version: 1,
    run_id: "run-done",
    continuation_id: "a".repeat(64),
    completed_at: "2026-09-16T00:00:00Z",
  };
  const workerUnderActive = {
    ...thread("worker-active-owner"),
    role: "worker" as const,
    coordinator_thread_id: "active-owner",
    completion,
  };
  const workerUnderArchived = {
    ...thread("worker-archived-owner"),
    role: "worker" as const,
    coordinator_thread_id: "archived-owner",
    completion,
  };
  workerThreads = [workerUnderActive, workerUnderArchived];
  // Even if stale observations carry unread=true on workers, workers stay excluded.
  results.observe({
    ...workerUnderActive,
    unread: true,
    read_state_version: 1,
  } as Schema<"ThreadSummary">);
  results.observe({
    ...workerUnderArchived,
    unread: true,
    read_state_version: 1,
  } as Schema<"ThreadSummary">);
  mount("/", false, results);
  const group = await screen.findByRole("region", { name: "One" });
  expect(within(group).queryByLabelText(/chats with new results/)).toBeNull();
  fireEvent.click(
    within(group).getByRole("button", { name: /^One/, expanded: false }),
  );
  await screen.findByRole("link", { name: /active-owner.*Coordinator/ });
  // Archived owner is not resurrected by an idle worker.
  expect(
    within(group).queryByRole("link", { name: /archived-owner/ }),
  ).toBeNull();
  // Active owner stays in read history without an unread dot.
  expect(within(group).queryByRole("img", { name: "New result" })).toBeNull();
  expect(
    within(group)
      .getByRole("link", { name: /active-owner.*Coordinator/ })
      .closest<HTMLElement>("[data-nav-bucket]")?.dataset.navBucket,
  ).toBe("recent");
  fireEvent.click(
    screen.getByRole("button", { name: "Expand workers for active-owner" }),
  );
  const workerLink = await screen.findByRole("link", {
    name: /worker-active-owner/,
  });
  expect(
    within(workerLink).queryByRole("img", { name: "New result" }),
  ).toBeNull();
  vi.restoreAllMocks();
});

it("forks from the thread menu, refreshes navigation and opens the new chat", async () => {
  const fetchOriginal = vi.mocked(fetch).getMockImplementation()!;
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const forkRequests: Request[] = [];
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    if (new URL(request.url).pathname.endsWith("/fork")) {
      forkRequests.push(request);
      await pending;
      return json({ ...thread("forked"), title: "Recent 1" });
    }
    return fetchOriginal(input, init);
  });
  mount("/threads/Recent%201");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByRole("button", { name: "One" }));
  await user.click(
    await screen.findByRole("button", { name: "Actions for Recent 1" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Fork chat" }));
  await waitFor(() => expect(forkRequests).toHaveLength(1));
  expect(forkRequests[0].method).toBe("POST");
  expect(new URL(forkRequests[0].url).pathname).toBe(
    "/api/threads/Recent%201/fork",
  );
  await user.click(
    screen.getByRole("button", { name: "Actions for Recent 1" }),
  );
  expect(
    (await screen.findByRole("menuitem", { name: "Fork chat" })).getAttribute(
      "aria-disabled",
    ),
  ).toBe("true");
  const before = activity.length;
  await act(async () => {
    finish();
  });
  await waitFor(() =>
    expect(screen.getByLabelText("Current route").textContent).toBe(
      "/threads/forked",
    ),
  );
  await waitFor(() => expect(activity.length).toBeGreaterThan(before));
});

it("keeps the source open and displays a fork failure without retrying the mutation", async () => {
  const fetchOriginal = vi.mocked(fetch).getMockImplementation()!;
  let forks = 0;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    if (new URL(request.url).pathname.endsWith("/fork")) {
      forks++;
      return json(
        {
          error: {
            message: "The original chat changed while copying.",
          },
        },
        409,
      );
    }
    return fetchOriginal(input, init);
  });
  mount("/threads/source");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByRole("button", { name: "One" }));
  await user.click(
    await screen.findByRole("button", { name: "Actions for Recent 1" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Fork chat" }));
  expect(
    await screen.findByText("The original chat changed while copying."),
  ).toBeTruthy();
  expect(screen.getByLabelText("Current route").textContent).toBe(
    "/threads/source",
  );
  expect(forks).toBe(1);
});

it("orders chats locally without navigating or writing server metadata, and restores touch order on reset", async () => {
  const mounted = mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  const link = await screen.findByRole("link", { name: "Recent 2" });
  const titles = () =>
    within(screen.getByRole("region", { name: "One" }))
      .getAllByRole("link")
      .map((node) => node.textContent);
  const original = titles();
  fireEvent.keyDown(link, { key: "ArrowUp", altKey: true });
  expect(titles().indexOf("Recent 2")).toBe(original.indexOf("Recent 2") - 1);
  expect(screen.getByLabelText("Current route").textContent).toBe("/");
  expect(writes).toHaveLength(0);
  mounted.unmount();
  mount();
  await screen.findByRole("link", { name: "Recent 2" });
  expect(titles().indexOf("Recent 2")).toBe(original.indexOf("Recent 2") - 1);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("button", { name: "Actions for One" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Reset chat order" }),
  );
  expect(titles()).toEqual(original);
});

it("version-checks cross-project drops and leaves the original chat in place on failure", async () => {
  const original = vi.mocked(fetch).getMockImplementation()!;
  const requests: unknown[] = [];
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    if (
      request.method === "PATCH" &&
      new URL(request.url).pathname.endsWith("/configuration")
    ) {
      requests.push(await request.json());
      return json(
        { error: { message: "Chat changed. Try moving it again." } },
        409,
      );
    }
    return original(input, init);
  });
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  const chat = await screen.findByRole("link", { name: "Recent 1" });
  const target = screen.getByRole("button", { name: "Two" });
  const scroller = document.querySelector<HTMLElement>(
    "[data-project-scroll]",
  )!;
  scroller.setPointerCapture = vi.fn();
  scroller.getBoundingClientRect = () =>
    ({ left: 0, top: 0, right: 220, bottom: 800 }) as DOMRect;
  Object.defineProperty(document, "elementFromPoint", {
    configurable: true,
    value: () => target,
  });
  const pointer = (element: Element | Window, type: string, y: number) => {
    const event = new MouseEvent(type, {
      bubbles: true,
      button: 0,
      buttons: type === "pointerup" ? 0 : 1,
      clientX: 20,
      clientY: y,
    });
    Object.defineProperty(event, "pointerId", { value: 1 });
    fireEvent(element, event);
  };
  pointer(chat, "pointerdown", 20);
  pointer(window, "pointermove", 300);
  pointer(window, "pointerup", 300);
  expect(
    await screen.findByText("Chat changed. Try moving it again."),
  ).toBeTruthy();
  expect(requests).toEqual([
    {
      expected_version: 1,
      patch: { project_id: "project-two", working_directory_mode: "project" },
    },
  ]);
  expect(
    within(screen.getByRole("region", { name: "One" })).getByRole("link", {
      name: "Recent 1",
    }),
  ).toBe(chat);
  expect(screen.getByLabelText("Current route").textContent).toBe("/");
});

it("switches between project groups and recent chats, retains pages, and changes the plus action", async () => {
  expectWarning("Sidebar read failed");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const view = mount();
  await user.click(await screen.findByRole("button", { name: "One" }));
  await screen.findByText("Recent 5");
  await user.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  await user.click(await screen.findByRole("menuitemradio", { name: "None" }));
  const recent = await screen.findByRole("region", {
    name: "Recent chats",
  });
  await within(recent).findByText("Newest chat");
  expect(within(recent).queryByText("Two")).toBeNull();
  expect(screen.queryByRole("button", { name: "Add project" })).toBeNull();
  expect(activity.at(-1)?.searchParams.get("include_active")).toBe("true");
  expect(activity.at(-1)?.searchParams.get("include_starred")).toBe("false");
  expect(activity.at(-1)?.searchParams.has("project_id")).toBe(false);
  failMore = true;
  await user.click(
    within(recent).getByRole("button", {
      name: "Show more recent chats",
    }),
  );
  await within(recent).findByText("Couldn't load more items.");
  expect(within(recent).getByText("Newest chat")).toBeTruthy();
  failMore = false;
  await user.click(
    within(recent).getByRole("button", {
      name: "Show more recent chats",
    }),
  );
  await within(recent).findByText("Older chat");
  await user.click(screen.getByRole("button", { name: "New chat" }));
  expect(screen.getByLabelText("Current route").textContent).toBe(
    "/new?project=",
  );
  await user.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  await user.click(
    await screen.findByRole("menuitemradio", { name: "Project" }),
  );
  expect(screen.getByText("Recent 5")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Add project" }));
  expect(
    await screen.findByRole("dialog", { name: "Add project" }),
  ).toBeTruthy();
  await user.keyboard("{Escape}");
  await user.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  await user.click(await screen.findByRole("menuitemradio", { name: "None" }));
  expect(screen.getByRole("link", { name: /Older chat/ })).toBeTruthy();
  view.unmount();
  mount();
  expect(
    await screen.findByRole("region", { name: "Recent chats" }),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "New chat" })).toBeTruthy();
});

it("omits the global Pinned section when no chats are pinned, and shows/hides it between shortcuts and Projects across pin and unpin", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount();
  const group = await screen.findByRole("region", { name: "One" });
  expect(screen.queryByRole("region", { name: "Pinned" })).toBeNull();

  fireEvent.click(
    within(group).getByRole("button", { name: /^One/, expanded: false }),
  );
  await within(group).findByRole("link", { name: "Recent 2" });

  await user.click(
    within(group).getByRole("button", { name: "Actions for Recent 2" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Pin chat" }));

  const pinned = await screen.findByRole("region", { name: "Pinned" });
  expect(within(pinned).getByRole("link", { name: "Recent 2" })).toBeTruthy();
  expect(within(group).queryByRole("link", { name: "Recent 2" })).toBeNull();
  // Global Pinned section sits after shortcuts (Inbox) and before the Projects list.
  const shortcuts = screen.getByRole("navigation", { name: "Chat shortcuts" });
  expect(
    shortcuts.compareDocumentPosition(pinned) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    pinned.compareDocumentPosition(group) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.getByLabelText("Current route").textContent).toBe("/");

  // Unpinning returns the chat to its Project and removes the entire Pinned section.
  await user.click(
    within(pinned).getByRole("button", { name: "Actions for Recent 2" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Unpin chat" }));
  await waitFor(() =>
    expect(screen.queryByRole("region", { name: "Pinned" })).toBeNull(),
  );
  await within(group).findByRole("link", { name: "Recent 2" });
  expect(screen.getByLabelText("Current route").textContent).toBe("/");
});

it("keeps pinned chats ordered newest-pinned first across Projects and Recent views without expanding collapsed Projects on selection", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  pinnedThreads = [
    {
      ...thread("Earlier pin", "project-one"),
      pinned: true,
      pinned_at: "2026-12-01T10:00:00Z",
    },
    {
      ...thread("Latest pin", "project-two"),
      pinned: true,
      pinned_at: "2026-12-02T09:00:00Z",
    },
    {
      ...thread("Whole second", null),
      pinned: true,
      pinned_at: "2026-12-02T10:00:00Z",
    },
    {
      ...thread("Sub second newer", "missing-project"),
      pinned: true,
      pinned_at: "2026-12-02T10:00:00.120000Z",
    },
  ];
  mount("/threads/Latest%20pin");
  const pinned = await screen.findByRole("region", { name: "Pinned" });
  const links = within(pinned).getAllByRole("link");
  expect(
    links.map((item) => item.querySelector("strong")!.textContent),
  ).toEqual(["Sub second newer", "Whole second", "Latest pin", "Earlier pin"]);
  // Project Two stays collapsed because its selected chat is already surfaced in Pinned.
  const projectTwo = await screen.findByRole("region", { name: "Two" });
  expect(
    within(projectTwo)
      .getByRole("button", { name: /^Two/ })
      .getAttribute("aria-expanded"),
  ).toBe("false");
  // Tooltip preserves owning project context on single-line pinned rows.
  expect(links.map((item) => item.querySelector("strong")!.title)).toEqual([
    "Sub second newer · Unavailable projects",
    "Whole second · Without a project",
    "Latest pin · Two",
    "Earlier pin · One",
  ]);

  // Switching to Recent view keeps Pinned above Recent without duplicating pinned chats.
  await user.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  await user.click(await screen.findByRole("menuitemradio", { name: "None" }));
  const recent = await screen.findByRole("region", { name: "Recent chats" });
  expect(
    pinned.compareDocumentPosition(recent) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(within(recent).queryByRole("link", { name: "Latest pin" })).toBeNull();
  expect(
    within(recent).queryByRole("link", { name: "Earlier pin" }),
  ).toBeNull();
});

it("hides an archived pinned chat immediately from Pinned without waiting for list refresh", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  pinnedThreads = [
    {
      ...thread("Pinned spec", "project-one"),
      pinned: true,
      pinned_at: "2026-12-02T10:00:00Z",
    },
  ];
  mount();
  const pinned = await screen.findByRole("region", { name: "Pinned" });
  await within(pinned).findByRole("link", { name: "Pinned spec" });
  await user.click(
    within(pinned).getByRole("button", { name: "Actions for Pinned spec" }),
  );
  let release!: () => void;
  pausePinned = new Promise<void>((resolve) => {
    release = resolve;
  });
  try {
    await user.click(
      await screen.findByRole("menuitem", { name: "Archive chat" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "Pinned" })).toBeNull(),
    );
  } finally {
    release();
  }
});

it("preserves sidebar rows and focus, aggregating only currently visible failed refreshes", async () => {
  expectWarning("Sidebar read failed");
  const fixture = fetch;
  const traffic: string[] = [];
  let fail = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      const read =
        url.pathname === "/api/projects"
          ? "projects"
          : url.pathname === "/api/threads/activity"
            ? (url.searchParams.get("project_id") ??
              (url.searchParams.get("pinned") === "true" ? "pinned" : "recent"))
            : undefined;
      if (read) traffic.push(read);
      if (fail && read)
        return Response.json(
          { error: { message: "Private upstream message" } },
          { status: read === "projects" ? 422 : 500 },
        );
      return fixture(request);
    }),
  );
  pinnedThreads = [{ ...thread("Retained pin"), pinned: true }];
  mount();
  const one = await screen.findByRole("button", { name: "One" });
  const two = screen.getByRole("button", { name: "Two" });
  fireEvent.click(one);
  fireEvent.click(two);
  const retained = await screen.findByRole("link", { name: "Recent 1" });
  await screen.findByRole("link", { name: "Other project" });
  await screen.findByRole("link", { name: "Retained pin" });
  retained.focus();
  fail = true;
  await act(() =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["projects"] }),
      queryClient.invalidateQueries({ queryKey: ["threads"] }),
    ]),
  );
  expect(screen.getAllByText(sidebarRefreshFailed)).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
  expect(document.activeElement).toBe(retained);
  expect(one.getAttribute("aria-expanded")).toBe("true");
  expect(screen.queryByText("Private upstream message")).toBeNull();
  const detail = screen.getByText("Details", {
    selector: "summary",
  }).parentElement;
  expect(detail?.textContent).toContain("/api/projects");
  expect(detail?.textContent).toContain("GET 422");
  expect(detail?.textContent).toContain("/api/threads/activity");
  expect(detail?.textContent).toContain("GET 500");
  fireEvent.click(two);
  await userEvent.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitemradio", { name: "None" }),
  );
  await screen.findByRole("region", { name: "Recent chats" });
  await waitFor(() =>
    expect(detail?.textContent).not.toContain("/api/projects"),
  );
  expect(screen.getAllByText(sidebarRefreshFailed)).toHaveLength(1);
  await userEvent.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitemradio", { name: "Project" }),
  );
  await waitFor(() => expect(detail?.textContent).toContain("/api/projects"));
  await waitFor(() =>
    expect(queryClient.isFetching({ queryKey: ["threads"] })).toBe(0),
  );
  traffic.length = 0;
  fail = false;
  const retry = screen.getByRole("button", { name: "Retry" });
  retry.focus();
  fireEvent.click(retry);
  await waitFor(() =>
    expect(screen.queryByText(sidebarRefreshFailed)).toBeNull(),
  );
  expect(traffic.toSorted()).toEqual(["pinned", "project-one", "projects"]);
  expect(document.activeElement?.hasAttribute("data-sidebar-read-scope")).toBe(
    true,
  );
});

it("retries a failed worker page using its existing cursor", async () => {
  expectWarning("Sidebar read failed");
  coordinators = [{ ...thread("Lead"), role: "coordinator" }];
  workerThreads = Array.from({ length: 6 }, (_, index) => ({
    ...thread(`Worker ${index + 1}`),
    role: "worker",
    coordinator_thread_id: "Lead",
  }));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "One" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Expand workers for Lead" }),
  );
  const workers = screen.getByLabelText("Workers for Lead");
  const more = await within(workers).findByRole("button", {
    name: "More workers",
  });
  failMore = true;
  fireEvent.click(more);
  await within(workers).findByText("Couldn't load more items.");
  expect(screen.queryByText(sidebarRefreshFailed)).toBeNull();
  expect(within(workers).getByRole("link", { name: "Worker 1" })).toBeTruthy();
  failMore = false;
  fireEvent.click(more);
  await within(workers).findByRole("link", { name: "Worker 6" });
  expect(
    activity
      .filter((url) => url.searchParams.get("coordinator_thread_id") === "Lead")
      .map((url) => url.searchParams.get("cursor")),
  ).toEqual([null, "workers-next", "workers-next"]);
});

it("retains only intersecting owner anchors with their original timestamp until the current key succeeds", async () => {
  let fail = false;
  let returned = [thread("one"), thread("two")];
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      fail
        ? json({}, 500)
        : json({ threads: returned, total: returned.length }),
    ),
  );
  const transport = testTransport();
  const { result, rerender } = renderHook(
    ({ ids }) => useThreadOwners(ids, true),
    {
      initialProps: { ids: ["one", "two"] },
      wrapper: ({ children }) => (
        <QueryClientProvider client={queryClient}>
          <TransportContext value={transport}>{children}</TransportContext>
        </QueryClientProvider>
      ),
    },
  );
  await waitFor(() =>
    expect(result.current.data?.map(({ thread_id }) => thread_id)).toEqual([
      "one",
      "two",
    ]),
  );
  const original = result.current.dataUpdatedAt;
  fail = true;
  rerender({ ids: ["one", "three"] });
  await waitFor(() => expect(result.current.error).toBeTruthy());
  expect(result.current.data?.map(({ thread_id }) => thread_id)).toEqual([
    "one",
  ]);
  expect(result.current.dataUpdatedAt).toBe(original);
  fail = false;
  returned = [];
  await act(() => result.current.refetch());
  await waitFor(() => expect(result.current.data).toEqual([]));
  fail = true;
  rerender({ ids: ["one", "four"] });
  await waitFor(() => expect(result.current.error).toBeTruthy());
  expect(result.current.data).toEqual([]);
});

it("groups status across Projects, keeps workers nested, and acknowledges only unread attention rows", async () => {
  localStorage.setItem("a13n-harness-ui.navigation-view", "status");
  const before = "2026-10-30T01:00:00Z";
  const after = "2026-10-30T02:00:00Z";
  const coordinator = {
    ...thread("Waiting owner"),
    role: "coordinator" as const,
    unarchived_worker_count: 1,
  };
  workerThreads = [
    {
      ...thread("Waiting worker"),
      role: "worker",
      coordinator_thread_id: coordinator.thread_id,
    },
  ];
  pinnedThreads = [{ ...thread("Pinned elsewhere"), pinned: true }];
  statusPage = (later) => ({
    rows: [{ thread: thread(later ? "Older completed" : "First completed") }],
    next_cursor: later ? null : "status-next",
    total: 8,
    active_rows: later
      ? []
      : [
          {
            thread: {
              ...thread("Running elsewhere", "project-two"),
              root_activity: { state: "running" },
            },
          },
          {
            thread: {
              ...thread("Active owner"),
              role: "coordinator",
              unarchived_worker_count: 2,
            },
            active_worker_count: 2,
          },
        ],
    pending_rows: later
      ? []
      : [
          {
            thread: {
              ...thread("Unread newest"),
              unread: true,
              touched_at: after,
              read_state_version: 4,
            },
          },
          {
            thread: {
              ...thread("Failed middle"),
              last_execution: { status: "failed" },
              touched_at: after,
            },
          },
          {
            thread: { ...coordinator, touched_at: before },
            waiting_worker: true,
          },
          {
            thread: {
              ...thread("Decision newer"),
              touched_at: after,
              unread: true,
              read_state_version: 2,
            },
            pending_decision: { count: 1 },
          },
        ],
  });
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount("/", false, new ResultTracker(testTransport()));
  const attention = within(
    await screen.findByRole("region", { name: "Needs attention" }),
  );
  expect(
    attention
      .getAllByRole("link")
      .map((link) => link.querySelector("strong")?.textContent),
  ).toEqual([
    "Decision newer",
    "Waiting owner",
    "Failed middle",
    "Unread newest",
  ]);
  expect(attention.getByText("Decision newer").getAttribute("title")).toBe(
    "Decision newer · One",
  );
  expect(
    attention
      .getByRole("link", { name: /^Unread newest/ })
      .getAttribute("aria-keyshortcuts"),
  ).toBeNull();
  expect(activity.at(-1)?.searchParams.get("independent_only")).toBe("true");
  await user.click(attention.getByRole("button", { name: /expand workers/i }));
  await attention.findByText("Waiting worker");
  const running = within(screen.getByRole("region", { name: "In progress" }));
  expect(running.getByText("Running elsewhere")).toBeTruthy();
  expect(running.getByLabelText("2 workers active")).toBeTruthy();
  await user.click(
    running.getByRole("button", { name: "Actions for Active owner" }),
  );
  expect(
    screen
      .getByRole("menuitem", { name: "Archive chat" })
      .getAttribute("aria-disabled"),
  ).toBe("true");
  await user.keyboard("{Escape}");
  await user.click(running.getByRole("button", { name: "In progress" }));
  expect(running.queryByRole("link")).toBeNull();
  expect(
    within(screen.getByRole("region", { name: "Pinned" })).getByText(
      "Pinned elsewhere",
    ),
  ).toBeTruthy();
  const completed = within(screen.getByRole("region", { name: "Completed" }));
  await user.click(
    completed.getByRole("button", { name: "Show more completed chats" }),
  );
  await completed.findByText("Older completed");
  await user.click(attention.getByRole("button", { name: "Mark all read" }));
  await waitFor(() =>
    expect(attention.queryByText("Unread newest")).toBeNull(),
  );
  expect(
    readAcks[0].map((item) => [item.thread_id, item.read_state_version]),
  ).toEqual([
    ["Decision newer", 2],
    ["Unread newest", 4],
  ]);
  expect(attention.getByText("Decision newer")).toBeTruthy();
  expect(attention.getByText("Failed middle")).toBeTruthy();
});

it("shows persistent opt-in metadata on Project, pinned, and expanded worker rows", async () => {
  const longBranch = "feature/a-branch-name-that-needs-room";
  const workerBranch = "worker-branch";
  const pr = {
    kind: "url" as const,
    url: "https://github.com/example/sample/pull/2225",
    label: null,
    created_at: "2026-10-30T01:00:00Z",
    updated_at: "2026-10-30T01:00:00Z",
    artifact: {
      provider: "github" as const,
      kind: "pr" as const,
      project_label: "example/sample",
      number: 2225,
      status: "merged" as const,
      title: "Improve checkout",
    },
  };
  const mr = {
    ...pr,
    url: "https://gitlab.com/group/sample/-/merge_requests/12/diffs#change",
    artifact: {
      provider: "gitlab" as const,
      kind: "mr" as const,
      project_label: "group/sample",
      number: 12,
      status: "open" as const,
      title: "Improve pipelines",
    },
  };
  const docs = {
    ...pr,
    url: "https://www.example.com/guide",
    label: null,
    artifact: null,
  };
  const owner = {
    ...thread("Pinned lead"),
    role: "coordinator" as const,
    pinned: true,
    unarchived_worker_count: 1,
  };
  pinnedThreads = [{ ...owner, touched_at: "2026-10-30T01:00:00Z" }];
  workerThreads = [
    {
      ...thread("Nested worker"),
      role: "worker",
      coordinator_thread_id: owner.thread_id,
    },
  ];
  metadataRows = {
    [owner.thread_id]: {
      git_branch: longBranch,
      default_device_remote: true,
      default_device_name: "Build Device",
      additional_device_count: 1,
      url_links: [mr, pr, docs],
    },
    [workerThreads[0].thread_id]: {
      git_branch: workerBranch,
      url_links: [docs],
    },
  };
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const view = mount();
  const pinned = within(await screen.findByRole("region", { name: "Pinned" }));
  expect(pinned.getByText("Pinned lead").getAttribute("title")).toBe(
    "Pinned lead · One",
  );
  expect(pinned.queryByText(longBranch)).toBeNull();
  expect(pinned.queryByText("!12")).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  for (const name of ["Branch", "Link", "Project", "Host", "Updated time"]) {
    const item = screen.getByRole("menuitemcheckbox", { name });
    expect(item.querySelector("svg")).toBeTruthy();
    expect(item.getAttribute("aria-checked")).toBe("false");
    await user.click(item);
    expect(item.getAttribute("aria-checked")).toBe("true");
  }
  await user.keyboard("{Escape}");
  const branchItem = pinned.getByText(longBranch).closest("[data-field]")!;
  expect(branchItem.getAttribute("data-field")).toBe("branch");
  expect(branchItem.querySelector("svg")).toBeTruthy();
  expect(pinned.getByText("Build Device +1")).toBeTruthy();
  const chatLink = pinned.getByRole("link", { name: /Pinned lead/ });
  const timestamp = new Intl.DateTimeFormat("en", {
    dateStyle: "full",
    timeStyle: "long",
  }).format(new Date(pinnedThreads[0].touched_at!));
  expect(chatLink.getAttribute("title")).toContain(timestamp);
  expect(chatLink.getAttribute("title")).not.toContain("Pinned lead · One");

  const multi = pinned.getByRole("button", { name: /!12.*\+2/ });
  expect(chatLink.contains(multi)).toBe(false);
  await user.hover(multi);
  const hoverPreview = await screen.findByRole("dialog", {
    name: "Linked URLs",
  });
  // Clicking right after hover opens should keep the popover open (stickIfOpen).
  await user.click(multi);
  expect(screen.getByRole("dialog", { name: "Linked URLs" })).toBe(
    hoverPreview,
  );
  const preview = within(hoverPreview);
  expect(
    preview.getAllByRole("link").map((link) => link.getAttribute("href")),
  ).toEqual([mr.url, pr.url, docs.url]);
  expect(
    preview
      .getByRole("link", { name: /!12 Improve pipelines Open/ })
      .getAttribute("href"),
  ).toBe(mr.url);
  expect(
    preview
      .getByRole("link", { name: /#2225 Improve checkout Merged/ })
      .getAttribute("target"),
  ).toBe("_blank");
  await user.keyboard("{Escape}");

  await user.click(pinned.getByRole("button", { name: /expand workers/i }));
  expect(await pinned.findByText(workerBranch)).toBeTruthy();
  const single = pinned.getByRole("link", { name: "example.com" });
  expect(single.getAttribute("href")).toBe(docs.url);
  expect(single.getAttribute("target")).toBe("_blank");
  expect(single.getAttribute("rel")).toBe("noopener noreferrer");
  expect(single.parentElement?.closest("a")).toBeNull();
  // jsdom does not track keyboard modality for :focus-visible after clicking.
  const matches = single.matches.bind(single);
  const focusVisible = vi
    .spyOn(single, "matches")
    .mockImplementation(
      (selector) => selector === ":focus-visible" || matches(selector),
    );
  act(() => single.focus());
  const singlePreview = await screen.findByRole("dialog", {
    name: "Linked URLs",
  });
  act(() => within(singlePreview).getByRole("link").focus());
  expect(screen.getByRole("dialog", { name: "Linked URLs" })).toBe(
    singlePreview,
  );
  const project = screen.getByRole("button", { name: "One" });
  act(() => project.focus());
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Linked URLs" })).toBeNull(),
  );
  expect(document.activeElement).toBe(project);
  focusVisible.mockRestore();
  await user.click(project);
  const group = within(screen.getByRole("region", { name: "One" }));
  expect(
    (await group.findAllByText("One")).some(
      (item) =>
        item.closest("[data-field]")?.getAttribute("data-field") === "project",
    ),
  ).toBe(true);
  view.unmount();
  mount();
  expect(await screen.findByText(longBranch)).toBeTruthy();
  expect(await screen.findByRole("button", { name: /!12.*\+2/ })).toBeTruthy();
});

it("never enables Branch, Link, or Host controls or row metadata for guest views", async () => {
  localStorage.setItem(
    "a13n-harness-ui.navigation-metadata",
    "branch,link,host",
  );
  pinnedThreads = [{ ...thread("Pinned sample"), pinned: true }];
  metadataRows = {
    "Pinned sample": {
      git_branch: "private-branch",
      default_device_remote: true,
      default_device_name: "Private device",
      url_links: [
        {
          kind: "url",
          url: "https://example.com/private",
          label: "Private link",
          created_at: "2026-10-30T01:00:00Z",
          updated_at: "2026-10-30T01:00:00Z",
        },
      ],
    },
  };
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount("/", false, null, undefined, false, true);
  await screen.findByText("Pinned sample");
  await user.click(
    screen.getByRole("button", { name: "Conversation display" }),
  );
  expect(
    screen
      .getAllByRole("menuitemcheckbox")
      .map((item) => item.textContent?.trim()),
  ).toEqual(["Project", "Updated time"]);
  expect(screen.queryByText("private-branch")).toBeNull();
  expect(screen.queryByText("Private device")).toBeNull();
  expect(screen.queryByText("Private link")).toBeNull();
});
