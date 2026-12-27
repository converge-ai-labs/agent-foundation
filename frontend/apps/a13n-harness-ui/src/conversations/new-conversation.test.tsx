import { displayFixture, displayItem } from "./test-display-fixture";
// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useContext, type ReactNode } from "react";
import { ToastProvider } from "a13n-ui";
import { HostViewContext } from "../app-plugins/context";
import { WorkbenchAppScope } from "../app-plugins/host-scope";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  Link,
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Y from "yjs";
import { GuestAccessContext, TransportContext } from "../transport/context";
import { createTransport, NetworkError } from "../transport/client";
import { ConnectivityContext } from "../shell/connection";
import { recoverQueries } from "../transport/query-recovery";
import { Realtime } from "../transport/realtime";
import { ComposerDrafts } from "./composer";
import { previewInput } from "./local-input";
import { ThreadDraft, decode, encode, replica, values } from "./draft";
import { NewConversationPage, newConversationPath } from "./new-conversation";
import {
  NewDraftStore,
  readOfflineDraft,
  saveOfflineDraft,
  threadIdForNewDraft,
} from "./new-draft";
import { DraftsPage } from "./drafts-page";
import {
  LegacyDraftRecovery,
  useImportLegacyDraft,
  useRecoverOfflineDrafts,
} from "./new-draft-session";
import { NewConversationDrafts } from "./composer-drafts";
import { UnsentProvider } from "./unsent";
import { i18n } from "../i18n";
import { ConversationPage } from "./conversation";
import { ConversationNavigation } from "./navigation";
import { ChatSearchProvider } from "./chat-search";
import { LiveThreadsProvider } from "./live-threads";
import type { Schema } from "../transport/client";

const id = `thread_${"a".repeat(32)}`;
const scope = "instance-one";
const path = newConversationPath("project-one");
const ownerId = `thread_${"c".repeat(32)}`;
let ownerArchived = false;
let createdOwner: string | undefined;
let writes: Request[];
let draftWrites: Request[];
let newRows: Map<string, Schema<"NewDraftDetail">>;
let replies: Schema<"DraftSummary">[];
let replyError = false;
let replyPause: Promise<void> | undefined;
let ownerRows: Schema<"ThreadSummary">[];
let recent:
  | { rows: Schema<"ThreadActivityView">[]; next_cursor: string | null }
  | undefined;
let discardPause: Promise<void> | undefined;
let terminalFrames: Map<string, (threadId: string) => void>;
let promotionWon: boolean;
let suppressAcknowledgement: boolean;
function activeNew() {
  return [...drafts].findLast(([key]) => key.startsWith("draft_"))!;
}
function draftDetail(
  draftId: string,
  settings: Partial<Schema<"NewDraftDetail">> = {},
): Schema<"NewDraftDetail"> {
  return {
    draft_id: draftId,
    config_version: 1,
    defaults: { project_id: "project-one" },
    created_at: "2026-12-10T20:00:00Z",
    updated_at: "2026-12-10T20:00:00Z",
    ...settings,
  };
}
function submittedWrites() {
  return writes.filter((request) =>
    new URL(request.url).pathname.endsWith("/submit"),
  );
}
function promotionWrites() {
  return writes.filter((request) =>
    new URL(request.url).pathname.endsWith("/promote"),
  );
}
function flushLocalDraft() {
  act(() => window.dispatchEvent(new Event("blur")));
}

async function materialize() {
  const [, draft] = activeNew();
  flushLocalDraft();
  await waitFor(() => expect(draft.synchronized).toBe(true));
}

async function send() {
  const button = screen.getByRole("button", { name: "Send" });
  await waitFor(() => expect(button).toHaveProperty("disabled", false));
  fireEvent.click(button);
}

let reads: string[];
let failure: "create" | "submit" | "reject" | "submit-reject" | null;
let directRows: Map<string, Schema<"ThreadDetail">>;
let directCreate: "lost" | "exists" | null;
let directReadFailure: boolean;
let paused: Promise<void> | undefined;
let releaseUpload: (() => void) | undefined;
const transports: ReturnType<typeof createTransport>[] = [];
const stopRecovery: (() => void)[] = [];
let readPaused: Promise<void> | undefined;
let readFailure = false;
let readMissing = false;
let historyPaused: Promise<void> | undefined;
let focusPaused: Promise<void> | undefined;
let focusUnavailable = false;
let focused: Schema<"ThreadFocusSnapshot"> | undefined;
let gitProject = false;
const threadDetail: Schema<"ThreadDetail"> = {
  thread: {
    thread_id: id,
    created_at: "2026-09-16",
    updated_at: "2026-09-16",
    metadata_version: 1,
    archived: false,
    continuation_state: "initial",
    root_activity: { state: "inactive" },
    configuration: {
      version: 1,
      project_id: "project-one",
      agent_source: { kind: "agent", id: "agent-one" },
      environment_profile_id: "environment-native",
    } as Schema<"ThreadConfigurationView">,
  },
  continuation_id: null,
  available_actions: ["run"],
};
let savedConfiguration: Schema<"ThreadConfigurationView">;
let drafts: Map<string, ThreadDraft>;
let creations: NewDraftStore;
let queries: QueryClient;
function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
beforeEach(() => {
  // jsdom has no Web Animations API used by the rename modal viewport.
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  writes = [];
  draftWrites = [];
  newRows = new Map();
  replies = [];
  replyError = false;
  replyPause = undefined;
  discardPause = undefined;
  ownerRows = [{ ...threadDetail.thread, title: "Saved conversation" }];
  recent = undefined;
  terminalFrames = new Map();
  promotionWon = true;
  suppressAcknowledgement = false;
  sessionStorage.clear();
  savedConfiguration = { ...threadDetail.thread.configuration };
  reads = [];
  ownerArchived = false;
  createdOwner = undefined;
  failure = null;
  directRows = new Map();
  directCreate = null;
  directReadFailure = false;
  paused = undefined;
  releaseUpload = undefined;
  readPaused = undefined;
  readFailure = false;
  readMissing = false;
  historyPaused = undefined;
  focusPaused = undefined;
  focused = undefined;
  focusUnavailable = false;
  gitProject = false;
  vi.spyOn(Realtime.prototype, "subscribe").mockImplementation(
    (subscription) => {
      let active = true;
      subscription.state("Connecting");
      const emit = () =>
        void Promise.resolve(focusPaused).then(() => {
          if (!active) return;
          if (focusUnavailable) {
            subscription.state("Reconnecting");
            return;
          }
          subscription.receive({
            kind: "snapshot",
            resume_cursor: "cursor-one",
            snapshot: focused ?? {
              epoch: "epoch-one",
              cutover_sequence: 0,
              thread:
                (subscription.root
                  ? directRows.get(subscription.root)
                  : undefined) ??
                (createdOwner
                  ? {
                      ...threadDetail,
                      thread: {
                        ...threadDetail.thread,
                        role: "worker",
                        coordinator_thread_id: createdOwner,
                      },
                    }
                  : {
                      ...threadDetail,
                      thread: {
                        ...threadDetail.thread,
                        configuration: savedConfiguration,
                      },
                    }),
            },
          });
        });
      emit();
      const close = () => {
        active = false;
      };
      close.restart = emit;
      close.retry = emit;
      return close;
    },
  );
  drafts = new Map();
  localStorage.clear();
  creations = new NewDraftStore();
  queries = new QueryClient({
    defaultOptions: {
      queries: { retry: false, retryDelay: 0, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => ({
      left: 0,
      top: 0,
      right: 0,
      bottom: 0,
      width: 0,
      height: 0,
    }),
  });
  const serverDrafts = new Map<
    string,
    { input: Y.Doc; options: Y.Doc; id: string }
  >();
  vi.spyOn(ThreadDraft.prototype, "connect").mockImplementation(function (
    this: ThreadDraft,
    _transport,
    threadId,
  ) {
    let active = true;
    const server = serverDrafts.get(threadId) ?? {
      input: new Y.Doc(),
      options: new Y.Doc(),
      id: threadId.startsWith("draft_") ? threadId : "draft-one",
    };
    serverDrafts.set(threadId, server);
    const acknowledge = () =>
      queueMicrotask(() => {
        if (active && !suppressAcknowledgement && !this.synchronized) {
          Y.applyUpdate(server.input, Y.encodeStateAsUpdate(this.doc));
          Y.applyUpdate(server.options, Y.encodeStateAsUpdate(this.optionsDoc));
          this.receive({
            draft_id: server.id,
            participant_id: "participant-one",
            participants: {},
            update_base64: encode(Y.encodeStateAsUpdate(server.input)),
            options_update_base64: encode(
              Y.encodeStateAsUpdate(server.options),
            ),
          });
        }
      });
    terminalFrames.set(threadId, (converted) => {
      serverDrafts.set(converted, server);
      this.receive(
        {
          draft_id: server.id,
          participant_id: "participant-one",
          participants: {},
          update_base64: encode(Y.encodeStateAsUpdate(server.input)),
          options_update_base64: encode(Y.encodeStateAsUpdate(server.options)),
          converted_thread_id: converted,
          closed: true,
        },
        threadId.startsWith("draft_"),
      );
    });
    this.doc.on("update", acknowledge);
    this.optionsDoc.on("update", acknowledge);
    acknowledge();
    return {
      presence() {},
      close: () => {
        active = false;
        terminalFrames.delete(threadId);
        this.doc.off("update", acknowledge);
        this.optionsDoc.off("update", acknowledge);
      },
    };
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      const pathname = url.pathname;
      if (request.method === "GET") {
        reads.push(pathname);
        if (pathname === "/api/drafts") {
          await replyPause;
          return replyError
            ? json({ error: { message: "Replies unavailable" } }, 500)
            : json(replies);
        }
        if (pathname === "/api/new-drafts")
          return json(
            [...newRows.values()]
              .filter((draft) => !draft.converted_thread_id)
              .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
              .map((draft) => ({
                ...draft,
                project_id: draft.defaults?.project_id,
              })),
          );
        if (pathname.startsWith("/api/new-drafts/")) {
          const row = newRows.get(pathname.split("/").at(-1)!);
          return row
            ? json(row)
            : json(
                {
                  error: { code: "draft_missing", message: "Draft not found." },
                },
                404,
              );
        }

        if (pathname === "/api/projects")
          return json([
            { project_id: "project-one", name: "Example project", roots: [] },
            { project_id: "project-two", name: "Second project", roots: [] },
          ]);
        if (pathname === "/api/setup")
          return json({ needed: false, draft_scope: scope });
        if (pathname === "/api/status")
          return json({ features: { host_git: gitProject } });
        if (pathname === "/api/host/git/repository")
          return json({ state: "repository" });
        if (pathname.endsWith("/links"))
          return json({
            worktrees: [],
            urls: [],
            worktree_mode_available: false,
          });
        if (pathname === "/api/devices") return json([]);
        if (pathname === "/api/selectors")
          return json({
            mcp_servers: [{ resource_id: "mcp-one", name: "Project search" }],
            agents: [
              { agent_id: "agent-one", name: "Writer", model_id: "model-one" },
              {
                agent_id: "agent-two",
                name: "Reviewer",
                model_id: "model-two",
              },
            ],
            models: [
              {
                model_id: "model-one",
                name: "Primary model",
                route: "custom:primary",
                thinking: {
                  status: "supported",
                  default_summary: "High",
                  options: [
                    {
                      value: null,
                      label: "Model default",
                      description: "High",
                    },
                    {
                      value: "low",
                      label: "Quick thinking",
                      description: "Published by the backend",
                    },
                  ],
                },
              },
              {
                model_id: "model-two",
                name: "Other model",
                route: "openai:other",
              },
            ],
            environments: [
              {
                profile_id: "environment-native",
                name: "Full Control",
                mode: "full-control",
              },
              {
                profile_id: "environment-sandbox",
                name: "Sandbox",
                mode: "sandbox",
                description: "Isolated local execution without networking.",
              },
            ],
          });
        if (pathname === `/api/threads/${ownerId}`)
          return json({
            ...threadDetail,
            thread: {
              ...threadDetail.thread,
              thread_id: ownerId,
              title: "Project manager",
              role: "coordinator",
              archived: ownerArchived,
            },
          });
        if (pathname.endsWith("/configuration"))
          return json({ next_run: { configuration: savedConfiguration } });
        if (pathname.startsWith("/api/inbox/threads/")) return json([]);
        const direct = directRows.get(
          pathname.match(/^\/api\/threads\/([^/]+)$/)?.[1] ?? "",
        );
        if (direct) {
          if (directReadFailure) throw new TypeError("Chat lookup unavailable");
          return json(direct);
        }
        if (pathname === `/api/threads/${id}`) {
          const detail =
            reads.filter((path) => path === pathname).length === 1
              ? threadDetail
              : (focused?.thread ?? threadDetail);
          await readPaused;
          if (readMissing)
            return json(
              {
                error: {
                  code: "thread_missing",
                  message: "Thread does not exist.",
                },
              },
              400,
            );
          if (readFailure)
            return json(
              { error: { message: "Thread detail unavailable" } },
              500,
            );
          return json(
            createdOwner
              ? {
                  ...detail,
                  thread: {
                    ...detail.thread,
                    role: "worker",
                    coordinator_thread_id: createdOwner,
                  },
                }
              : {
                  ...detail,
                  thread: {
                    ...detail.thread,
                    configuration:
                      focused?.thread?.thread.configuration ??
                      savedConfiguration,
                  },
                },
          );
        }
        if (pathname.endsWith("/tasks")) return json({ tasks: [] });
        if (pathname.endsWith("/mcp/inputs")) return json([]);
        if (pathname.endsWith("/children"))
          return json({ executions: [], total: 0 });
        if (pathname.endsWith("/usage"))
          return json({
            root: { tokens: [], known_cost: "0", unknown_model_costs: 0 },
          });
        if (pathname.endsWith("/context-usage") || pathname.endsWith("/skills"))
          return json({});
        if (pathname === "/api/threads/activity") {
          if (
            recent &&
            url.searchParams.get("project_id") === "project-one" &&
            url.searchParams.get("limit") === "5"
          ) {
            if (url.searchParams.has("cursor"))
              return json({ rows: [{ thread: ownerRows.at(-1)! }], total: 6 });
            return json({ ...recent, total: 6 });
          }
          return json({ rows: [], active_rows: [], total: 0 });
        }
        if (pathname.startsWith("/api/operations/"))
          return json({
            receipt: { receipt_id: "receipt-one", thread_id: id },
            status: "completed",
          });
        if (/^\/api\/threads\/[^/]+\/display$/.test(pathname)) {
          await historyPaused;
          return json(
            displayFixture({
              continuation_id: "initial:one",
              entries: [],
              next_cursor: null,
            }),
          );
        }
        throw new Error(`Unexpected read ${url}`);
      }
      if (pathname.endsWith("configuration-preview")) {
        const defaults = await request.json();
        return json({
          configuration: {
            project_id: defaults.project_id ?? null,
            agent_source: { id: defaults.agent_id || "agent-one" },
            environment_profile_id:
              defaults.environment_profile_id ??
              (gitProject ? "environment-sandbox" : "environment-native"),
            local_roots:
              defaults.local_roots ?? (gitProject ? ["/checkout"] : []),
            default_environment:
              defaults.default_environment ?? (gitProject ? "workspace" : null),
          },
        });
      }
      if (pathname === "/api/threads/lookup") {
        const { thread_ids } = (await request.json()) as Schema<"ThreadLookup">;
        return json({
          threads: ownerRows.filter((thread) =>
            thread_ids.includes(thread.thread_id),
          ),
        });
      }
      if (pathname === "/api/threads" && request.method === "POST") {
        writes.push(request.clone());
        const { thread_id, defaults } = await request.json();
        directRows.set(thread_id, {
          ...threadDetail,
          thread: {
            ...threadDetail.thread,
            thread_id,
            configuration: {
              ...threadDetail.thread.configuration,
              project_id: defaults.project_id,
            },
          },
        });
        if (directCreate === "lost")
          throw new TypeError("Chat acknowledgement lost");
        if (directCreate === "exists")
          return json(
            { error: { code: "thread_exists", message: "Chat exists" } },
            409,
          );
        return json({ thread_id }, 201);
      }
      if (pathname === "/api/new-drafts") {
        draftWrites.push(request.clone());
        const { draft_id, update_base64, options_update_base64, ...settings } =
          (await request.json()) as Schema<"NewDraftCreate">;
        await paused;
        if (failure === "reject")
          return json({ error: { message: "Configuration not ready" } }, 400);
        if (newRows.has(draft_id!)) return json(newRows.get(draft_id!));
        const input = replica(decode(update_base64!));
        const options = replica(decode(options_update_base64!));
        serverDrafts.set(draft_id!, { input, options, id: draft_id! });
        const row = draftDetail(draft_id!, {
          ...settings,
          preview_text: values(input).prompt,
        });
        newRows.set(draft_id!, row);
        return json(row, 201);
      }
      if (
        pathname.startsWith("/api/new-drafts/") &&
        request.method === "PATCH"
      ) {
        draftWrites.push(request.clone());
        const draftId = pathname.split("/").at(-1)!;
        const current = newRows.get(draftId)!;
        const { expected_version, ...patch } =
          (await request.json()) as Schema<"NewDraftPatch">;
        if (current.config_version !== expected_version)
          return json(
            {
              error: {
                code: "draft_config_conflict",
                message: "Draft settings changed elsewhere.",
              },
            },
            409,
          );
        const next = {
          ...current,
          ...patch,
          config_version: expected_version + 1,
        };
        newRows.set(draftId, next as Schema<"NewDraftDetail">);
        return json(next);
      }
      if (
        pathname.startsWith("/api/new-drafts/") &&
        request.method === "DELETE"
      ) {
        draftWrites.push(request.clone());
        await discardPause;
        newRows.delete(pathname.split("/").at(-1)!);
        return new Response(null, { status: 204 });
      }
      if (pathname.endsWith("/promote")) {
        writes.push(request.clone());
        const draftId = pathname.split("/").at(-2)!;
        const draft = newRows.get(draftId)!;
        const { expected_version, source_id } =
          (await request.json()) as Schema<"NewDraftPromoteRequest">;
        if (expected_version !== draft.config_version)
          return json(
            {
              error: {
                code: "draft_config_conflict",
                message: "Draft settings changed elsewhere.",
              },
            },
            409,
          );
        createdOwner = draft.coordinator_thread_id ?? undefined;
        terminalFrames.get(draftId)?.(id);
        newRows.set(draftId, {
          ...draft,
          converted_thread_id: id,
          conversion_source_id: source_id,
        });
        if (failure === "create")
          throw new TypeError("Promotion acknowledgement lost");
        return json({
          draft_id: draftId,
          thread: threadDetail.thread,
          created_now: promotionWon,
          conversion_source_id: source_id,
        });
      }
      // A timer-driven activity lookup is a read sent as POST: it fails like any unmocked read and is
      // not a write, so write counts do not depend on whether its timer fired before an assertion.
      if (pathname === "/api/threads/activity/lookup")
        throw new Error(`Unexpected read ${url}`);
      writes.push(request.clone());
      if (pathname.endsWith("/configuration") && request.method === "PATCH") {
        const { expected_version, patch } = await request.json();
        if (expected_version !== savedConfiguration.version)
          return json(
            {
              error: {
                code: "thread_configuration_conflict",
                message: "Configuration changed",
              },
            },
            409,
          );
        savedConfiguration = {
          ...savedConfiguration,
          ...patch,
          version: expected_version + 1,
        };
        return json({
          ...threadDetail.thread,
          configuration: savedConfiguration,
        });
      }
      if (pathname.endsWith("/attachments"))
        return json({
          attachment_id: "attachment-one",
          name: "notes.txt",
          size: 5,
          media_type: "text/plain",
        });
      if (pathname.endsWith("/submit")) {
        if (failure === "submit-reject")
          return json({ error: { message: "Chat busy" } }, 409);
        if (failure === "submit")
          throw new TypeError("Submission acknowledgement lost");
        return json({
          thread_id: pathname.split("/").at(-2),
          receipt_id: "receipt-one",
        });
      }
      throw new Error(`Unexpected request ${request.method} ${url}`);
    }),
  );
});
afterEach(async () => {
  cleanup();
  for (const stop of stopRecovery.splice(0)) stop();
  for (const transport of transports.splice(0)) transport.close();
  releaseUpload?.();
  await i18n.changeLanguage("en");
  creations.dispose();
  queries.clear();
  for (const draft of drafts.values()) {
    draft.undo.destroy();
    draft.doc.destroy();
  }
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
function DraftRecovery({ children }: { children: ReactNode }) {
  const recovery = useImportLegacyDraft();
  useRecoverOfflineDrafts();
  return <LegacyDraftRecovery value={recovery}>{children}</LegacyDraftRecovery>;
}
function Location() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="Location">{location.pathname}</output>
      <output aria-label="Search">{location.search}</output>
      <button
        onClick={() => void navigate(`/drafts/${[...newRows.keys()].at(-1)}`)}
      >
        Return to draft
      </button>
    </>
  );
}
function AppProjectProbe() {
  const context = useContext(HostViewContext);
  return (
    <output aria-label="App project">
      {context?.activeProjectId} {context?.activeProject?.name}
    </output>
  );
}
function mount(
  initial = path,
  sidebar = false,
  coordinatorByDefault = false,
  guest: Schema<"ShareAccess"> | null = null,
  recover: boolean | (() => Promise<() => void>) = false,
  appProject = false,
) {
  const transport = createTransport("test", () => {});
  transports.push(transport);
  if (recover) {
    stopRecovery.push(recoverQueries(queries, transport.connectivity));
    stopRecovery.push(
      transport.connectivity.start(
        typeof recover === "function" ? recover : async () => () => {},
        () => {},
      ),
    );
  }
  return render(
    <QueryClientProvider client={queries}>
      <ConnectivityContext value={recover ? transport.connectivity : null}>
        <TransportContext value={transport}>
          <ComposerDrafts value={drafts}>
            <NewConversationDrafts value={creations}>
              <MemoryRouter initialEntries={[initial]}>
                <LiveThreadsProvider>
                  <UnsentProvider>
                    {sidebar && (
                      <ChatSearchProvider>
                        <ConversationNavigation />
                      </ChatSearchProvider>
                    )}
                    <Link to="/settings">Settings</Link>

                    <Link to="/">Home</Link>
                    <Link to={newConversationPath("project-two")}>
                      New in second project
                    </Link>
                    <Link to={newConversationPath()}>New without project</Link>
                    <Location />
                    {appProject && (
                      <ToastProvider closeLabel="Dismiss notification">
                        <WorkbenchAppScope
                          isMobile={false}
                          features={{}}
                          profile={{ display_name: "Test", color: "#000000" }}
                        >
                          <AppProjectProbe />
                        </WorkbenchAppScope>
                      </ToastProvider>
                    )}
                    <DraftRecovery>
                      <Routes>
                        <Route
                          path="/new"
                          element={
                            <NewConversationPage
                              coordinatorByDefault={coordinatorByDefault}
                              profile={{
                                display_name: "Test",
                                color: "#000000",
                              }}
                              unauthorized={() => {}}
                            />
                          }
                        />
                        <Route path="/drafts" element={<DraftsPage />} />
                        <Route
                          path="/drafts/:draftId"
                          element={
                            <NewConversationPage
                              coordinatorByDefault={coordinatorByDefault}
                              profile={{
                                display_name: "Test",
                                color: "#000000",
                              }}
                              unauthorized={() => {}}
                            />
                          }
                        />
                        <Route
                          path="/"
                          element={
                            <NewConversationPage
                              coordinatorByDefault={coordinatorByDefault}
                              profile={{
                                display_name: "Test",
                                color: "#000000",
                              }}
                              unauthorized={() => {}}
                            />
                          }
                        />
                        <Route
                          path="/threads/:threadId"
                          element={
                            <GuestAccessContext value={guest}>
                              <ConversationPage
                                profile={{
                                  display_name: "Test",
                                  color: "#000000",
                                }}
                                unauthorized={() => {}}
                              />
                            </GuestAccessContext>
                          }
                        />
                        <Route path="*" element={<p>Other page</p>} />
                      </Routes>
                    </DraftRecovery>
                  </UnsentProvider>
                </LiveThreadsProvider>
              </MemoryRouter>
            </NewConversationDrafts>
          </ComposerDrafts>
        </TransportContext>
      </ConnectivityContext>
    </QueryClientProvider>,
  );
}
async function fill(projectName = "Example project") {
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  await waitFor(() =>
    expect(
      screen
        .getByLabelText(/^Agent: Writer\. Model:/)
        .getAttribute("aria-label"),
    ).toContain("Writer"),
  );
  expect(
    screen.getByRole("combobox", { name: "Project" }).textContent,
  ).toContain(projectName);
  act(() => activeNew()[1].doc.getText("text").insert(0, "Build this"));
}

it("distinguishes inherited choices and sends an independent model without changing the agent binding", async () => {
  const capture = vi.spyOn(ThreadDraft.prototype, "capture");
  const user = (await import("@testing-library/user-event")).default.setup();
  mount();
  await fill();
  expect(screen.queryByRole("button", { name: "Composer help" })).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  await user.click(screen.getByRole("button", { name: "Agent" }));
  expect(
    await screen.findByRole("button", { name: /Writer.*Default/ }),
  ).toBeTruthy();
  expect(
    screen.getByRole("button", { name: /Writer.*agent-one/ }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: /Reviewer.*agent-two/ }));
  await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Model" }));
  expect(
    (await screen.findByRole("button", { name: /Agent default/ })).textContent,
  ).toContain("Other model");
  await user.click(screen.getByRole("button", { name: "Primary model" }));
  await user.click(screen.getByRole("button", { name: "Thinking" }));
  await user.click(screen.getByRole("button", { name: /Quick thinking/ }));
  await user.keyboard("[Escape]");
  flushLocalDraft();
  await waitFor(() =>
    expect([...newRows.values()][0]?.defaults?.model_controls?.thinking).toBe(
      "low",
    ),
  );
  await user.click(screen.getByRole("link", { name: "Settings" }));
  await user.click(screen.getByRole("button", { name: "Return to draft" }));
  expect(
    screen.getByLabelText(/^Agent: Reviewer\. Model:/).textContent,
  ).toContain("Primary model");
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  await user.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(writes).toHaveLength(2));
  expect(await draftWrites.at(-1)!.json()).toMatchObject({
    defaults: {
      project_id: "project-one",
      agent_id: "agent-two",
      default_model_id: "model-one",
      model_controls: { thinking: "low" },
    },
  });
  expect(await submittedWrites()[0].json()).toEqual({
    draft: capture.mock.results.at(-1)!.value.snapshot,
    mode: "normal",
    parts: ["Build this"],
    source_id: expect.stringMatching(/^input_[0-9a-f]{32}$/),
  });
});

it.each(["direct", "promotion"])(
  "keeps the first bubble through the %s route change",
  async (mode) => {
    const view = mount();
    await fill();
    if (mode === "promotion") await materialize();
    const [alias, original] = activeNew();
    const frames: boolean[] = [];
    const sample = () => {
      frames.push(
        !!view.container
          .querySelector('[data-harness-region="transcript"]')
          ?.textContent?.includes("Build this"),
      );
    };
    // Check the outgoing route too: React can commit it again between Send
    // and the router's transition to the saved conversation.
    const observer = new MutationObserver(sample);
    await send();
    sample();
    observer.observe(view.container, { childList: true, subtree: true });
    let frame = 0;
    const tick = () => {
      sample();
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    try {
      await waitFor(() =>
        expect(screen.getByLabelText("Location").textContent).toMatch(
          /^\/threads\//,
        ),
      );
      await new Promise<void>((resolve) =>
        requestAnimationFrame(() => resolve()),
      );
      expect(frames).not.toContain(false);
      expect(drafts.has(alias)).toBe(false);
      expect([...drafts.values()]).toContain(original);
    } finally {
      observer.disconnect();
      cancelAnimationFrame(frame);
    }
  },
);

it("keeps accepted input and the next prompt visible while the new chat loads", async () => {
  let resume!: () => void;
  let resumeHistory!: () => void;
  readPaused = focusPaused = new Promise<void>((resolve) => {
    resume = resolve;
  });
  historyPaused = new Promise<void>((resolve) => {
    resumeHistory = resolve;
  });
  const view = mount();
  await fill();
  await materialize();
  await send();
  await waitFor(() =>
    expect(
      vi
        .mocked(Realtime.prototype.subscribe)
        .mock.calls.some(([channel]) => channel.root === id),
    ).toBe(true),
  );
  const editor = view.container.querySelector('[role="textbox"]')!;
  const input = screen.getByText("Build this");
  expect(screen.getByLabelText("Location").textContent).toBe(`/threads/${id}`);
  expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBe(editor);
  expect(input.closest("[inert]")).toBeNull();
  expect(screen.queryByText("Opening chat…")).toBeNull();
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  expect(document.activeElement).toBe(editor);
  expect(writes).toHaveLength(2);
  await act(async () => resume());
  await waitFor(() => expect(reads).toContain(`/api/threads/${id}/display`));
  expect(drafts.get(id)!.status).toBe("Connected");
  expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBe(editor);
  expect(screen.getByText("Build this")).toBe(input);
  expect(screen.queryByText("Opening chat…")).toBeNull();
  await act(async () => resumeHistory());
  expect(await screen.findByRole("textbox", { name: "Shared prompt" })).toBe(
    editor,
  );
  expect(screen.queryByText("Opening chat…")).toBeNull();
  expect(document.activeElement).toBe(editor);
  expect(screen.getByText("Build this")).toBe(input);
  expect(screen.queryByText("Start something together.")).toBeNull();
  expect(writes).toHaveLength(2);
  // Later observations do not replace the composer or re-enter loading.
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Follow up"));
  await act(async () => {
    await queries.invalidateQueries({ queryKey: ["thread", id] });
  });
  expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBe(editor);
  expect(editor.textContent).toBe("Follow up");
  expect(document.activeElement).toBe(editor);
  expect(screen.queryByText("Opening chat…")).toBeNull();
});

function reload(initial = path) {
  cleanup();
  creations.dispose();
  for (const draft of drafts.values()) {
    draft.undo.destroy();
    draft.doc.destroy();
  }
  drafts = new Map();
  creations = new NewDraftStore();
  return mount(initial);
}

it("uses the focused first frame without waiting for a slow detail read or allowing it to roll status back", async () => {
  let release!: () => void;
  readPaused = new Promise<void>((resolve) => {
    release = resolve;
  });
  focused = {
    epoch: "epoch-one",
    cutover_sequence: 1,
    thread: {
      ...threadDetail,
      thread: {
        ...threadDetail.thread,
        root_activity: {
          state: "running",
          run_id: "run-one",
          receipt_id: "receipt-one",
          available_actions: ["cancel", "steer"],
        },
      },
      available_actions: ["cancel", "steer"],
    },
    root_operation: {
      receipt: { thread_id: id, receipt_id: "receipt-one" },
      status: "running",
    } as Schema<"RootOperationView">,
  };
  let releaseFocus!: () => void;
  focusPaused = new Promise<void>((resolve) => {
    releaseFocus = resolve;
  });
  let staleRequest: Request | undefined;
  let staleResponse: Promise<Response> | undefined;
  const fetcher = globalThis.fetch;
  vi.stubGlobal("fetch", (request: Request) => {
    const response = fetcher(request);
    if (
      !staleRequest &&
      request.method === "GET" &&
      new URL(request.url).pathname === `/api/threads/${id}`
    ) {
      staleRequest = request;
      staleResponse = response;
    }
    return response;
  });
  let input: HTMLElement;
  try {
    mount();
    await fill();
    await materialize();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(staleRequest?.signal.aborted).toBe(false));
    await act(async () => releaseFocus());
    await screen.findByRole("button", { name: "Stop" });
    input = screen.getByText("Build this");
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    );
    expect(screen.queryByText("Loading saved history…")).toBeNull();
    expect(writes).toHaveLength(2);
    expect(staleRequest?.signal.aborted).toBe(true);
    await act(async () => {
      release();
      await staleResponse;
    });
  } finally {
    releaseFocus();
    release();
  }
  expect(screen.getByText("Build this")).toBe(input);
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  expect(drafts.get(id)!.localInputs[0].state).toBe("accepted");
});

it("keeps saved history at the real bottom after viewport resize without reclaiming a manual reading position", async () => {
  vi.useFakeTimers({
    toFake: ["requestAnimationFrame", "cancelAnimationFrame"],
  });
  const advanceFrame = () => act(() => vi.advanceTimersToNextFrame());
  const targets = new Set<Element>();
  let resized!: () => void;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resized = callback;
      }
      observe(target: Element) {
        targets.add(target);
      }
      disconnect() {
        targets.clear();
      }
    },
  );
  const originalFetch = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    if (
      new URL(
        request instanceof Request ? request.url : String(request),
      ).pathname.endsWith("/display")
    )
      return json(
        displayFixture({
          continuation_id: "initial:one",
          entries: [
            {
              position: 0,
              message_kind: "response" as const,
              parts: [{ kind: "assistant" as const, text: "Saved response" }],
            },
          ],
          next_cursor: null,
        }),
      );
    return originalFetch(request);
  });
  const view = mount(`/threads/${id}`);
  await screen.findByText("Saved response");
  const reader = view.container.querySelector(
    '[class*="reading"]',
  )! as HTMLElement;
  let height = 600;
  let contentHeight = 2000;
  let top = 0;
  Object.defineProperties(reader, {
    scrollHeight: { get: () => contentHeight },
    clientHeight: { get: () => height },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = Math.max(0, Math.min(value, contentHeight - height));
      },
    },
  });
  expect(targets.has(reader)).toBe(true);
  // Drain any initial history/observer frame before testing the resize batch.
  advanceFrame();
  const frames = vi.spyOn(window, "requestAnimationFrame");
  act(() => {
    resized();
    resized();
  });
  expect(frames).toHaveBeenCalledOnce();
  advanceFrame();
  expect(top).toBe(1400);
  frames.mockRestore();
  height = 560;
  act(() => resized());
  advanceFrame();
  expect(top).toBe(1440);
  // Streaming commits must not start an animation for ResizeObserver to cancel.
  // Simulate a line arriving and then a Markdown reflow reducing its height.
  for (const next of [2026, 2052, 2026]) {
    contentHeight = next;
    await act(async () => {
      queries.setQueriesData(
        { queryKey: ["thread", id, "history"] },
        {
          pages: [
            {
              continuation_id: "initial:one",
              entries: [
                {
                  position: 0,
                  message_kind: "response" as const,
                  parts: [
                    { kind: "assistant" as const, text: `Updated ${next}` },
                  ],
                },
              ],
              next_cursor: null,
            },
          ],
          pageParams: [undefined],
        },
      );
    });
    await screen.findByText(`Updated ${next}`);
    expect(top).toBe(contentHeight - height);
    act(() => resized());
    expect(top).toBe(contentHeight - height);
  }
  contentHeight = 2000;
  act(() => resized());
  advanceFrame();
  expect(top).toBe(1440);
  fireEvent.wheel(reader, { deltaY: -30 });
  reader.scrollTop -= 30;
  fireEvent.scroll(reader);
  height = 540;
  act(() => resized());
  advanceFrame();
  expect(top).toBe(1410);
  contentHeight += 100;
  act(() => resized());
  advanceFrame();
  expect(top).toBe(1410);
});

it("reveals setup errors instead of trapping a retained new draft behind loading", async () => {
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) =>
    new URL((request as Request).url).pathname.endsWith("configuration-preview")
      ? json({ error: { message: "Choose an available agent" } }, 400)
      : original(request),
  );
  mount();
  const editor = await screen.findByRole("textbox", { name: "Message" });
  expect(screen.getByText("Choose an available agent")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Continue setup" })).toBeTruthy();
  expect(screen.queryByText("Preparing your chat…")).toBeNull();
  act(() => activeNew()[1].doc.getText("text").insert(0, "Keep this"));
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(writes).toHaveLength(0);
  expect(values(activeNew()[1].doc).prompt).toBe("Keep this");
});

it("shows cached history before replay and draft sync while keeping Send guarded", async () => {
  let release!: () => void;
  focusPaused = new Promise<void>((resolve) => {
    release = resolve;
  });
  const connect = vi
    .mocked(ThreadDraft.prototype.connect)
    .getMockImplementation()!;
  let synchronize!: () => void;
  vi.mocked(ThreadDraft.prototype.connect).mockImplementation(function (
    this: ThreadDraft,
    ...args
  ) {
    synchronize = () => {
      connect.apply(this, args);
    };
    return { presence() {}, close() {} };
  });
  queries.setQueryData(["thread", id, "detail"], threadDetail);
  queries.setQueryData(["thread", id, "history", null], {
    pages: [
      {
        continuation_id: "initial:one",
        entries: [
          {
            position: 0,
            message_kind: "response" as const,
            parts: [{ kind: "assistant" as const, text: "Cached body" }],
          },
        ],
        next_cursor: null,
      },
    ],
    pageParams: [undefined],
  });
  mount(`/threads/${id}?compose=1`);
  expect(screen.getByText("Cached body")).toBeTruthy();
  expect(screen.queryByText("Opening chat…")).toBeNull();
  const editor = await screen.findByRole("textbox", { name: "Shared prompt" });
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Waiting for sync"));
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(writes).toHaveLength(0);
  expect(drafts.get(id)!.synchronized).toBe(false);
  act(() => drafts.get(id)!.doc.getText("text").delete(0, 16));
  await act(async () => {
    synchronize();
    release();
  });
  expect(document.activeElement).toBe(editor);
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Continue our work"));
  await waitFor(() => expect(drafts.get(id)!.synchronized).toBe(true));
  fireEvent.keyDown(editor, { key: "Enter" });
  await waitFor(() => expect(writes).toHaveLength(1));
  await waitFor(() => expect(values(drafts.get(id)!.doc).prompt).toBe(""));
  expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBe(editor);
  expect(screen.queryByText("Opening chat…")).toBeNull();
  expect(screen.getByText("Continue our work")).toBeTruthy();
});

it("stops automatic history reads on failure and retries from the single boundary", async () => {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => {
    release = resolve;
  });
  const requests: string[] = [];
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/display")) return original(request);
    const cursor = url.searchParams.get("cursor") ?? "latest";
    requests.push(cursor);
    if (cursor === "previous" && requests.length === 2) {
      await pending;
      return json(
        { error: { message: "History temporarily unavailable" } },
        503,
      );
    }
    const earlier = cursor === "previous";
    const position = earlier ? 0 : 10;
    return json(
      displayFixture({
        continuation_id: "initial:one",
        entries: [
          {
            position,
            message_kind: "request",
            parts: [
              {
                kind: "user",
                text: earlier ? "Previous task" : "Current task",
              },
            ],
          },
          {
            position: position + 1,
            message_kind: "response",
            parts: [
              {
                kind: "assistant",
                text: earlier ? "Previous answer" : "Current answer",
              },
            ],
          },
        ],
        turns: [
          {
            turn_id: cursor,
            input_position: position,
            end_position: position + 2,
            preview: "",
          },
        ],
        next_cursor: earlier ? null : "previous",
      }),
    );
  });
  const view = mount(`/threads/${id}`);
  const reader =
    view.container.querySelector<HTMLElement>('[class*="reading"]')!;
  let top = 800;
  Object.defineProperties(reader, {
    clientHeight: { get: () => 600 },
    scrollHeight: {
      get: () =>
        1400 + (reader.textContent?.includes("Previous answer") ? 900 : 0),
    },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = value;
      },
    },
  });
  await screen.findByText("Current answer");
  expect(requests).toEqual(["latest"]);
  expect(
    screen.queryByRole("button", { name: "Retry loading earlier messages" }),
  ).toBeNull();
  const boundary = screen.getByRole("button", { name: "Show more" });
  fireEvent.wheel(reader, { deltaY: -100 });
  reader.scrollTop = 40;
  fireEvent.scroll(reader);
  await waitFor(() => expect(boundary.hasAttribute("disabled")).toBe(true));
  expect(boundary.isConnected).toBe(true);
  expect(boundary.textContent).toBe("Show more");
  reader.scrollTop = 15;
  fireEvent.scroll(reader);
  expect(
    await screen.findByRole("button", { name: "Loading earlier messages…" }),
  ).toBe(boundary);
  release();
  const retry = await screen.findByRole("button", {
    name: "Retry loading earlier messages",
  });
  fireEvent.scroll(reader);
  await act(async () => {});
  expect(requests).toEqual(["latest", "previous"]);
  expect(screen.getByText("Current answer")).toBeTruthy();
  expect(top).toBe(15);
  fireEvent.click(retry);
  await screen.findByText("Previous answer");
  expect(requests).toEqual(["latest", "previous", "previous"]);
  expect(top).toBe(915);
  expect(
    screen.queryByRole("button", { name: "Retry loading earlier messages" }),
  ).toBeNull();
});

function mockConversationWindows() {
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    const turn = (old: boolean) => ({
      turn_id: old ? "old" : "latest",
      input_position: old ? 0 : 10,
      end_position: old ? 2 : 12,
      final_position: old ? 1 : 11,
      preview: old ? "Earlier task" : "Latest task",
      tool_count: 0,
      steering_count: 0,
    });
    if (url.pathname === `/api/threads/${id}/input-history`)
      return json({
        continuation_id: "initial:one",
        history_revision: 0,
        turns: [turn(false), turn(true)],
      });
    if (!/\/(display|transcript)$/.test(url.pathname)) return original(request);
    const old = url.searchParams.get("turn_id") === "old";
    return json(
      displayFixture({
        continuation_id: "initial:one",
        entries: [
          {
            position: old ? 0 : 10,
            message_kind: "request" as const,
            parts: [
              { kind: "user", text: old ? "Earlier task" : "Latest task" },
            ],
          },
          {
            position: old ? 1 : 11,
            message_kind: "response" as const,
            parts: [
              {
                kind: "assistant",
                text: old ? "Earlier answer" : "Latest answer",
              },
            ],
          },
        ],
        turns: [turn(old)],
        newer_cursor: old ? "later" : null,
        earlier_turns_cursor: old ? null : "earlier",
      }),
    );
  });
}

it.each([true, false])(
  "lands on an input after a hidden image description (submission source: %s)",
  async (withSource) => {
    const input = `input_${"d".repeat(32)}`;
    const requests: (string | null)[] = [];
    const original = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (request) => {
      const url = new URL((request as Request).url);
      if (url.pathname === `/api/threads/${id}/input-history`)
        return json({
          continuation_id: "initial:one",
          history_revision: 0,
          turns: [
            { turn_id: "next", preview: "Next task" },
            { turn_id: input, preview: "Review this image" },
          ],
        });
      if (!url.pathname.endsWith("/display")) return original(request);
      requests.push(url.searchParams.get("turn_id"));
      return json({
        continuation_id: "initial:one",
        covered_first: 1,
        covered_last: 4,
        items: [
          displayItem("description", 1, "text_message", {
            role: "user",
            metadata: { display: false },
            text: "Hidden image description",
          }),
          displayItem("image", 2, "text_message", {
            role: "user",
            text: "Review this image",
            metadata: withSource ? { source_id: input } : {},
          }),
          displayItem("answer", 3, "text_message", {
            role: "assistant",
            text: "Image reviewed",
          }),
          displayItem("next", 4, "text_message", {
            role: "user",
            text: "Next task",
          }),
        ],
        turns: [
          {
            turn_id: input,
            input_ordinal: 1,
            end_ordinal: 4,
            thread_message: false,
            preview: "Review this image",
          },
          {
            turn_id: "next",
            input_ordinal: 4,
            end_ordinal: 5,
            thread_message: false,
            preview: "Next task",
          },
        ],
      });
    });
    const { reader } = mountCheckpointReader();
    const tick = await screen.findByRole("button", {
      name: "Review this image",
    });
    const section = reader.querySelector<HTMLElement>(
      `[data-turn-id="${input}"]`,
    )!;
    if (withSource)
      expect(
        section
          .querySelector("[data-turn-input]")
          ?.getAttribute("data-reading-ordinal"),
      ).toBe("2");
    fireEvent.click(tick);
    await waitFor(() =>
      expect(document.activeElement).toBe(
        reader.querySelector(`[data-turn-id="${input}"]`),
      ),
    );
    expect(requests).toEqual(withSource ? [null] : [null, input]);
  },
);

it("opens the input window when the visible section has only the end of that turn", async () => {
  mockConversationWindows();
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/display") || url.searchParams.get("turn_id"))
      return original(request);
    return json(
      displayFixture({
        continuation_id: "initial:one",
        earlier_turns_cursor: "before",
        turns: [
          {
            turn_id: "old",
            input_position: 0,
            end_position: 2,
            preview: "Earlier task",
          },
        ],
        entries: [
          {
            position: 1,
            message_kind: "response",
            parts: [{ kind: "assistant", text: "Partial answer" }],
          },
        ],
      }),
    );
  });
  const { reader } = mountCheckpointReader();
  expect(
    (await screen.findByText("Partial answer"))
      .closest("[data-turn-id]")
      ?.getAttribute("data-turn-id"),
  ).toBe("old");
  fireEvent.click(await screen.findByRole("button", { name: "Earlier task" }));
  await screen.findByText("Earlier answer");
  expect(
    reader.querySelector('[data-turn-id="old"] [data-turn-input]')?.textContent,
  ).toContain("Earlier task");
  expect(document.activeElement).toBe(
    reader.querySelector('[data-turn-id="old"]'),
  );
});

it("returns from a historical input without treating changes to that window as new tail output", async () => {
  mockConversationWindows();
  const { container } = mount(`/threads/${id}`);
  const reader = container.querySelector<HTMLElement>('[class*="reading"]')!;
  Object.defineProperties(reader, {
    clientHeight: { value: 600 },
    scrollHeight: { value: 650 },
  });
  await screen.findByText("Latest answer");
  fireEvent.click(await screen.findByRole("button", { name: "Earlier task" }));
  await screen.findByText("Earlier answer");
  expect(screen.queryByText("Latest answer")).toBeNull();
  // Jumping to an older window shows one Back to latest pill (not duplicate
  // Back to latest + New output).
  expect(
    screen.getAllByRole("button", { name: "Back to latest" }),
  ).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "New output" })).toBeNull();
  expect(screen.getByRole("button", { name: "Load newer" })).toBeTruthy();
  // A refreshed checkpoint adds output while this historical window is open.
  await act(async () => {
    queries.setQueriesData<{ pages: Schema<"TranscriptPage">[] }>(
      { queryKey: ["thread", id, "history", null, "old"] },
      (current) =>
        current && {
          ...current,
          pages: current.pages.map((page) => ({
            ...page,
            entries: [
              ...page.entries,
              {
                position: 2,
                message_kind: "response" as const,
                parts: [
                  {
                    kind: "assistant" as const,
                    text: "Additional checkpoint output",
                  },
                ],
              },
            ],
          })),
        },
    );
  });
  expect(screen.queryByRole("button", { name: "New output" })).toBeNull();
  fireEvent.click(
    await screen.findByRole("button", { name: "Back to latest" }),
  );
  await screen.findByText("Latest answer");
  expect(screen.queryByText("Earlier answer")).toBeNull();
  expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
});

it("keeps Back to latest when a ResizeObserver pass runs before a deferred historical window arrives", async () => {
  const originalResizeObserver = globalThis.ResizeObserver;
  const resizeCallbacks: ResizeObserverCallback[] = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: ResizeObserverCallback) {
        resizeCallbacks.push(callback);
      }
      observe() {}
      disconnect() {}
    },
  );
  try {
    mockConversationWindows();
    const baseFetch = vi.mocked(fetch).getMockImplementation()!;
    let releaseOld!: () => void;
    const oldGate = new Promise<void>((resolve) => {
      releaseOld = resolve;
    });
    vi.mocked(fetch).mockImplementation(async (request) => {
      const url = new URL((request as Request).url);
      if (
        /\/(display|transcript)$/.test(url.pathname) &&
        url.searchParams.get("turn_id") === "old"
      ) {
        await oldGate;
        return json(
          displayFixture({
            continuation_id: "initial:one",
            entries: [
              {
                position: 0,
                message_kind: "request" as const,
                parts: [{ kind: "user", text: "Earlier task" }],
              },
              {
                position: 1,
                message_kind: "response" as const,
                parts: [{ kind: "assistant", text: "Earlier answer" }],
              },
              {
                position: 2,
                message_kind: "response" as const,
                parts: [{ kind: "assistant", text: "Earlier follow-up" }],
              },
            ],
            turns: [
              {
                turn_id: "old",
                input_position: 0,
                end_position: 3,
                final_position: 2,
                preview: "Earlier task",
                tool_count: 0,
                steering_count: 0,
              },
            ],
            newer_cursor: "later",
            earlier_turns_cursor: null,
          }),
        );
      }
      return baseFetch(request);
    });
    mountCheckpointReader();
    await screen.findByText("Latest answer");
    fireEvent.click(
      await screen.findByRole("button", { name: "Earlier task" }),
    );
    // Simulate an intervening ResizeObserver layout pass while the old window is still loading.
    await act(async () => {
      for (const callback of resizeCallbacks)
        callback([], {} as ResizeObserver);
      await new Promise((resolve) => requestAnimationFrame(resolve));
    });
    await act(async () => releaseOld());
    await screen.findByText("Earlier follow-up");
    expect(
      screen.getAllByRole("button", { name: "Back to latest" }),
    ).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "New output" })).toBeNull();
  } finally {
    vi.stubGlobal("ResizeObserver", originalResizeObserver);
  }
});

it("keeps following bottom after clicks or taps without scrolling, and pauses only when scrolling upward", async () => {
  mockConversationWindows();
  const view = mountCheckpointReader();
  const answer = await screen.findByText("Latest answer");
  await waitFor(() => expect(view.reader.scrollTop).toBe(800));

  // Clicking or tapping text inside the transcript without scrolling must not
  // detach bottom-following or persist follow: false.
  fireEvent.pointerDown(answer);
  fireEvent.touchStart(answer);
  view.unmount();
  expect(
    JSON.parse(localStorage.getItem(`a13n-harness-ui.scroll.${id}`) ?? "{}"),
  ).toMatchObject({ follow: true });

  // A warm reopen can measure synchronously during mount, before a test can
  // define geometry on the new reader element.
  vi.spyOn(Element.prototype, "clientHeight", "get").mockImplementation(
    function (this: Element) {
      return this.matches('[class*="reading"]') ? 600 : 0;
    },
  );
  vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(
    function (this: Element) {
      return this.matches('[class*="reading"]') ? 1400 : 0;
    },
  );
  const reopened = mountCheckpointReader();
  await screen.findByText("Latest answer");
  await waitFor(() => expect(reopened.reader.scrollTop).toBe(800));
  scrollUpFromLatest(reopened.reader);
  reopened.unmount();
  expect(
    JSON.parse(localStorage.getItem(`a13n-harness-ui.scroll.${id}`) ?? "{}"),
  ).toMatchObject({ top: 500, follow: false });
});

const acpQuestionText = "Which output format?";
const acpQuestion: Schema<"McpInputRequestView"> = {
  request_id: "mcpinp-question",
  thread_id: id,
  source: "acp",
  server_id: "acp-antigravity",
  server_name: "Antigravity",
  run_id: "run-one",
  mode: "question",
  message: "",
  questions: [
    {
      header: "Format",
      question: acpQuestionText,
      options: [{ label: "JSON", description: "Machine-readable output" }],
    },
  ],
  state: "pending",
  expires_at: "2099-01-01T00:00:00Z",
};
const nativeQuestionText = "Which project should I use?";
const nativeQuestion: Schema<"StructuredQuestionRequestView"> = {
  kind: "question",
  request_id: "question-one",
  tool_name: "ask_user_question",
  questions: [
    {
      header: "Project",
      question: nativeQuestionText,
      options: [{ label: "Example project", description: "Use this project" }],
    },
  ],
};
const responseButton = () =>
  screen.queryByRole("button", { name: "Response needed" });

function mountResponseConversation({
  acp = false,
  native = false,
  guest = null,
}: {
  acp?: boolean;
  native?: boolean;
  guest?: Schema<"ShareAccess"> | null;
} = {}) {
  let requests = acp ? [acpQuestion] : [];
  const operation = {
    receipt: {
      receipt_id: "receipt-one",
      thread_id: id,
      submitted_at: "2026-09-16T00:00:00Z",
    },
    status: "running",
  } satisfies Schema<"RootOperationView">;
  focused = {
    epoch: "epoch-one",
    cutover_sequence: 0,
    thread: {
      ...threadDetail,
      thread: {
        ...threadDetail.thread,
        root_activity: {
          state: "running",
          run_id: "run-one",
          receipt_id: "receipt-one",
        },
      },
      available_actions: ["cancel", "steer"],
      deferred_requests: native
        ? [
            {
              request_id: nativeQuestion.request_id,
              kind: "external",
              tool_name: nativeQuestion.tool_name,
            },
          ]
        : [],
    },
    root_operation: operation,
    mcp_inputs: guest ? [] : requests,
  };
  const mcpPath = `/api/threads/${id}/mcp/inputs`;
  const mcpKey = ["thread", id, "mcp-inputs"];
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const pathname = new URL((request as Request).url).pathname;
    if ((request as Request).method === "GET") {
      if (pathname === mcpPath) {
        reads.push(pathname);
        return json(requests);
      }
      if (pathname === `/api/threads/${id}/decisions`)
        return json({
          continuation_id: "initial:one",
          requests: [nativeQuestion],
        });
      if (pathname === "/api/operations/receipt-one") return json(operation);
    }
    return original(request);
  });
  mockConversationWindows();
  vi.stubGlobal("matchMedia", () => ({
    matches: true, // Reduced motion keeps scroll jumps synchronous.
    addEventListener() {},
    removeEventListener() {},
  }));
  const { container } = mount(`/threads/${id}`, false, false, guest);
  const reader = container.querySelector<HTMLElement>('[class*="reading"]')!;
  const bottom = 800;
  let top = 0;
  Object.defineProperties(reader, {
    clientHeight: { get: () => 600 },
    scrollHeight: { get: () => 1400 },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = Math.max(0, Math.min(value, bottom));
      },
    },
  });
  return {
    bottom,
    reader,
    mcpPath,
    async updateAcp(state: Schema<"McpInputRequestView">["state"]) {
      requests = [{ ...acpQuestion, state }];
      await act(() => queries.invalidateQueries({ queryKey: mcpKey }));
    },
  };
}

function scrollUpFromLatest(reader: HTMLElement) {
  fireEvent.wheel(reader, { deltaY: -300 });
  reader.scrollTop -= 300;
  fireEvent.scroll(reader);
}

function mountCheckpointReader() {
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal("CSS", { escape: (text: string) => text });
  const { container, unmount } = mount(`/threads/${id}`);
  const reader = container.querySelector<HTMLElement>('[class*="reading"]')!;
  let height = 1400;
  Object.defineProperties(reader, {
    clientHeight: { value: 600 },
    scrollHeight: { get: () => height },
  });
  return {
    reader,
    unmount,
    fit() {
      height = 600;
      reader.scrollTop = 0;
    },
  };
}

function replaceCheckpoint(continuation_id: string) {
  return act(async () => {
    queries.setQueryData(["thread", id, "detail"], {
      ...threadDetail,
      continuation_id,
    });
  });
}

function assistantItem(item: string, ordinal: number, text: string) {
  return displayItem(item, ordinal, "text_message", {
    role: "assistant",
    text,
  });
}

it.each(["wheel", "ArrowUp", "PageUp", "Home"])(
  "loads older messages without detaching on a short conversation (%s)",
  async (gesture) => {
    const original = vi.mocked(fetch).getMockImplementation()!;
    const earlier = vi.fn();
    vi.mocked(fetch).mockImplementation(async (request) => {
      const url = new URL((request as Request).url);
      if (!url.pathname.endsWith("/display")) return original(request);
      const continuation = url.searchParams.get("continuation_id");
      const cursor = url.searchParams.get("cursor");
      if (cursor) earlier(cursor, url.searchParams.get("window"));
      return json({
        continuation_id: continuation,
        items: cursor
          ? [assistantItem("earlier", 1, "Older answer")]
          : continuation === "C1"
            ? [assistantItem("new", 3, "New checkpoint answer")]
            : [assistantItem("latest", 2, "Current answer")],
        turns: [],
        earlier_cursor: !cursor && continuation !== "C1" ? "older" : null,
      });
    });
    const { reader, fit } = mountCheckpointReader();
    await screen.findByText("Current answer");
    expect(earlier).not.toHaveBeenCalled();
    fit();
    if (gesture === "wheel") fireEvent.wheel(reader, { deltaY: -20 });
    else fireEvent.keyDown(reader, { key: gesture });
    await screen.findByText("Older answer");
    expect(earlier).toHaveBeenCalledExactlyOnceWith("older", "conversation");
    await replaceCheckpoint("C1");
    await screen.findByText("New checkpoint answer");
    expect(screen.queryByRole("button", { name: "New output" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
  },
);

async function openPendingReadingWindow() {
  let complete!: () => void;
  const pending = new Promise<void>((resolve) => (complete = resolve));
  const exact = vi.fn();
  const historyItem = assistantItem("reading-item", 10, "Earlier output");
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/display")) return original(request);
    const replacement = url.searchParams.get("continuation_id") === "C1";
    const item = url.searchParams.get("item_id");
    if (item) {
      exact(item, url.searchParams.get("ordinal"));
      await pending;
    }
    return json({
      continuation_id: replacement ? "C1" : "initial:one",
      items: [
        replacement && !item
          ? assistantItem("latest-item", 20, "Latest checkpoint output")
          : historyItem,
      ],
      turns: [],
      later_cursor: item ? "newer" : null,
    });
  });
  const { reader } = mountCheckpointReader();
  const rect = HTMLElement.prototype.getBoundingClientRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      return this.dataset.readingItem === "reading-item"
        ? new DOMRect(0, 520 - reader.scrollTop, 500, 100)
        : rect.call(this);
    },
  );
  await screen.findByText("Earlier output");
  expect(reader.scrollTop).toBe(800);
  scrollUpFromLatest(reader);
  await replaceCheckpoint("C1");
  await waitFor(() => expect(exact).toHaveBeenCalledWith("reading-item", "10"));
  expect(screen.getByText("Earlier output")).toBeTruthy();
  return { reader, complete: () => act(async () => complete()) };
}

it("returns to the latest checkpoint on Send from an auto-reanchored window", async () => {
  const { complete } = await openPendingReadingWindow();
  await complete();
  await screen.findByRole("button", { name: "Back to latest" });
  act(() =>
    drafts.get(id)!.doc.getText("text").insert(0, "Continue from the latest"),
  );
  await send();
  await screen.findByText("Latest checkpoint output");
  expect(screen.getByText("Continue from the latest")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
  expect(submittedWrites()).toHaveLength(1);
});

it("follows the new checkpoint when the reader returns to bottom before an exact re-anchor resolves", async () => {
  const { reader, complete } = await openPendingReadingWindow();
  reader.scrollTop = 800;
  fireEvent.scroll(reader);
  await screen.findByText("Latest checkpoint output");
  await complete();
  expect(screen.getByText("Latest checkpoint output")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
  expect(reader.scrollTop).toBe(800);
});

it("does not announce a previously displayed live block when the checkpoint saves it", async () => {
  const saved = assistantItem("saved", 0, "Saved context");
  const accepted = assistantItem("run-one:A", 1, "Already displayed");
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/display")) return original(request);
    const replacement = url.searchParams.get("continuation_id") === "C1";
    return json({
      continuation_id: replacement ? "C1" : "initial:one",
      items: replacement ? [saved, accepted] : [saved],
      turns: [],
    });
  });
  focused = {
    epoch: "epoch-one",
    cutover_sequence: 0,
    thread: threadDetail,
    root_stream: {
      thread_id: id,
      run_id: "run-one",
      base_continuation_id: null,
      event_count: 0,
    },
  };
  const { reader } = mountCheckpointReader();
  await screen.findByText("Saved context");
  const [subscription] = vi
    .mocked(Realtime.prototype.subscribe)
    .mock.calls.find(([subscription]) => subscription.root === id)!;
  let sequence = 0;
  const receive = (type: string, payload: Record<string, unknown>) =>
    subscription.receive({
      kind: "event",
      resume_cursor: `cursor-${++sequence}`,
      event: {
        epoch: "epoch-one",
        sequence,
        thread_id: id,
        root_thread_id: id,
        run_id: "run-one",
        run_kind: "root",
        event_type: type,
        payload: { type, ...payload },
      },
    });
  act(() => {
    receive("TEXT_MESSAGE_CONTENT", {
      messageId: "A",
      delta: "Already displayed",
    });
    receive("CUSTOM", {
      name: "a13n.harness_ui.checkpoint",
      value: { event: { continuation_id: "C1" } },
    });
    receive("TEXT_MESSAGE_CONTENT", {
      messageId: "B",
      delta: "Still streaming",
    });
  });
  await screen.findByText("Already displayed");
  await screen.findByText("Still streaming");
  await act(async () => new Promise(requestAnimationFrame));
  scrollUpFromLatest(reader);
  focused = { ...focused, thread: { ...threadDetail, continuation_id: "C1" } };
  await replaceCheckpoint("C1");
  await waitFor(() =>
    expect(
      screen
        .getByText("Already displayed")
        .closest('[data-reading-item="run-one:A"]'),
    ).toBeTruthy(),
  );
  expect(screen.getByText("Still streaming")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "New output" })).toBeNull();

  act(() =>
    receive("TEXT_MESSAGE_CONTENT", {
      messageId: "B",
      delta: " with new content",
    }),
  );
  await screen.findByText("Still streaming with new content");
  expect(
    await screen.findByRole("button", { name: "New output" }),
  ).toBeTruthy();
});

it.each(["expired"] as const)(
  "clears an %s ACP question without sending a response",
  async (state) => {
    const { reader, updateAcp } = mountResponseConversation({ acp: true });
    await screen.findByText("Latest answer");
    await screen.findByText(acpQuestionText);
    scrollUpFromLatest(reader);
    expect(responseButton()).toBeTruthy();
    await updateAcp(state);
    await screen.findByText("Working…");
    expect(screen.queryByText(acpQuestionText)).toBeNull();
    expect(responseButton()).toBeNull();
    expect(screen.queryByRole("button", { name: "New output" })).toBeNull();
    expect(writes).toHaveLength(0);
  },
);

it("neither fetches nor reveals owner-only ACP input in a guest chat", async () => {
  const { reader, mcpPath, updateAcp } = mountResponseConversation({
    acp: true,
    guest: {
      title: "Shared conversation",
      grant: {
        share_id: "share-one",
        scope: "thread",
        target_id: id,
        permission: "view",
        created_at: "2026-09-16T00:00:00Z",
        expires_at: "2099-01-01T00:00:00Z",
      },
    },
  });
  await screen.findByText("Latest answer");
  await screen.findByText("Working…");
  // A disabled query can still see cache data; the view must ignore it.
  act(() => {
    queries.setQueryData(["thread", id, "mcp-inputs"], [acpQuestion]);
  });
  await updateAcp("pending");
  scrollUpFromLatest(reader);
  expect(screen.getByText("Working…")).toBeTruthy();
  expect(screen.queryByText(acpQuestionText)).toBeNull();
  expect(responseButton()).toBeNull();
  expect(reads).not.toContain(mcpPath);
  expect(writes).toHaveLength(0);
});

it("selects MCP servers from Chat options before the first message", async () => {
  mount();
  await fill();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("button", { name: "Chat options" }));
  await user.click(await screen.findByRole("button", { name: "Connections" }));
  await user.click(
    await screen.findByRole("button", { name: /^MCP servers: Default/ }),
  );
  await user.click(
    await screen.findByRole("checkbox", { name: "Project search" }),
  );
  await user.keyboard("{Escape}");
  await materialize();
  await send();
  await waitFor(() =>
    expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
      true,
    ),
  );
  expect(await draftWrites.at(-1)!.json()).toHaveProperty(
    "defaults.mcp_server_ids",
    ["mcp-one"],
  );
});

it("offers Worktree after switching a new Git chat to Full Control and submits the selected mode", async () => {
  gitProject = true;
  mount();
  await fill();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const options = screen.getByRole("button", { name: "Chat options" });
  await user.click(options);
  expect(screen.queryByRole("switch", { name: "Worktree" })).toBeNull();
  const trigger = await screen.findByRole("button", { name: "Environments" });
  await waitFor(() => expect(trigger.hasAttribute("disabled")).toBe(false));
  await user.click(trigger);
  await user.click(screen.getByRole("combobox", { name: "Local mode" }));
  await user.click(await screen.findByRole("option", { name: /Full Control/ }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Environments" })).toBeNull(),
  );
  await user.click(options);
  await user.click(await screen.findByRole("switch", { name: "Worktree" }));
  await user.click(options);
  expect(
    screen.getByRole("button", { name: "Turn off worktree mode" }),
  ).toBeTruthy();
  await materialize();
  await send();
  await waitFor(() =>
    expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
      true,
    ),
  );
  const submit = writes.find((request) => request.url.endsWith("/submit"))!;
  const submitted = await submit.json();
  expect(submitted.mode).toBe("worktree");
  expect(submitted).not.toHaveProperty("environment");
  expect(await draftWrites.at(-1)!.json()).toHaveProperty(
    "defaults.environment_profile_id",
    "environment-native",
  );
  await waitFor(() => expect(drafts.get(id)!.mode).toBe("normal"));
});

it("repairs a failed creation preview and omits followed directories and the reset profile for a worker", async () => {
  const draftId = `draft_${"b".repeat(32)}`;
  newRows.set(
    draftId,
    draftDetail(draftId, {
      coordinator_thread_id: ownerId,
      defaults: {
        project_id: "project-one",
        local_roots: ["/reviewed"],
        environment_bindings: [],
        default_environment: "workspace",
        environment_profile_id: "environment-removed",
      },
    }),
  );
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    if (
      new URL(request.url).pathname.endsWith("configuration-preview") &&
      (await request.clone().json()).environment_profile_id ===
        "environment-removed"
    ) {
      return json(
        {
          error: {
            code: "thread_environment_missing",
            message: "Local mode no longer exists.",
          },
        },
        400,
      );
    }
    return original(request);
  });
  mount(`/drafts/${draftId}`);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await screen.findByRole("textbox", { name: "Shared prompt" });
  act(() => activeNew()[1].doc.getText("text").insert(0, "Keep my draft"));
  const send = screen.getByRole<HTMLButtonElement>("button", {
    name: "Send",
  });
  expect(send.disabled).toBe(true);
  await user.click(screen.getByRole("button", { name: "Chat options" }));
  await user.click(screen.getByRole("button", { name: "Environments" }));
  await screen.findByText("Applies when this chat is created.");
  await user.click(
    screen.getByRole("button", {
      name: "Follow Coordinator",
    }),
  );
  await user.click(screen.getByRole("combobox", { name: "Local mode" }));
  await user.click(screen.getByRole("option", { name: /Use default/ }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(send.disabled).toBe(false));
  fireEvent.click(send);
  await waitFor(() =>
    expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
      true,
    ),
  );
  const { defaults, coordinator_thread_id } = await draftWrites.at(-1)!.json();
  expect(coordinator_thread_id).toBe(ownerId);
  expect(defaults.project_id).toBe("project-one");
  for (const field of [
    "local_roots",
    "environment_bindings",
    "default_environment",
    "environment_profile_id",
  ])
    expect(defaults).not.toHaveProperty(field);
});

it("keeps inherited Project directories after materializing a draft with remote bindings", async () => {
  const projectDirectories = {
    default_environment: "workspace",
    environment_bindings: [
      {
        device_id: "device-build",
        alias: "build",
        working_directory: "/remote-project",
      },
    ],
  };
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const pathname = new URL(request.url).pathname;
    if (pathname === "/api/projects") {
      return json([
        {
          project_id: "project-one",
          name: "Example project",
          roots: ["/project-root"],
          defaults: projectDirectories,
        },
      ]);
    }
    if (pathname.endsWith("configuration-preview")) {
      const defaults = await request.clone().json();
      if (defaults.project_id === "project-one") {
        if (defaults.default_environment === null)
          return json({ error: { code: "thread_environment_invalid" } }, 400);
        const response = await original(request);
        const result = await response.json();
        return json({
          configuration: {
            ...result.configuration,
            ...projectDirectories,
            local_roots: defaults.local_roots ?? ["/project-root"],
            working_directory_mode: [
              "local_roots",
              "environment_bindings",
              "default_environment",
            ].some((field) => field in defaults)
              ? "custom"
              : "project",
          },
        });
      }
    }
    return original(request);
  });
  mount(newConversationPath());
  await fill("Without a project");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const openEnvironments = async () => {
    await user.click(screen.getByRole("button", { name: "Chat options" }));
    await user.click(screen.getByRole("button", { name: "Environments" }));
  };
  await openEnvironments();
  expect(
    screen.queryByRole("group", { name: "Working directory source" }),
  ).toBeNull();
  expect(screen.getByRole("button", { name: "Add directory" })).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Apply" }));
  await user.click(screen.getByRole("combobox", { name: "Project" }));
  await user.click(screen.getByRole("option", { name: "Example project" }));
  const send = screen.getByRole<HTMLButtonElement>("button", {
    name: "Send",
  });
  await waitFor(() => expect(send.disabled).toBe(false));
  await openEnvironments();
  expect(
    screen.getByRole("button", { name: "Follow Project", pressed: true }),
  ).toBeTruthy();
  expect(screen.getByText("/project-root")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await materialize();
  await waitFor(() => expect(send.disabled).toBe(false));
  await user.click(send);
  await waitFor(() =>
    expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
      true,
    ),
  );
  expect((await draftWrites.at(-1)!.json()).defaults).toEqual({
    project_id: "project-one",
  });
});

it("only uses inherited directories from a Project preview when the Project list fails", async () => {
  const bindings = [
    {
      device_id: "device-build",
      alias: "build",
      working_directory: "/remote-project",
    },
  ];
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const pathname = new URL(request.url).pathname;
    if (pathname === "/api/projects")
      return json({ error: { message: "Project list unavailable" } }, 500);
    if (pathname.endsWith("configuration-preview")) {
      const response = await original(request);
      const { configuration } = await response.json();
      return json({
        configuration: {
          ...configuration,
          working_directory_mode: "project",
          local_roots: ["/project-root"],
          environment_bindings: bindings,
          default_environment: "build",
        },
      });
    }
    return original(request);
  });

  mount();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByRole("button", { name: "Chat options" }));
  await user.click(screen.getByRole("button", { name: "Environments" }));
  const dialog = within(screen.getByRole("dialog", { name: "Environments" }));
  const apply = dialog.getByRole<HTMLButtonElement>("button", {
    name: "Apply",
  });
  expect(queries.getQueryState(["projects"])?.status).toBe("error");
  expect(queries.getQueryData(["projects"])).toBeUndefined();

  expect(
    dialog.getByRole("button", { name: "Follow Project", pressed: true }),
  ).toBeTruthy();
  expect(dialog.getByText("/project-root")).toBeTruthy();
  expect(dialog.queryByText("Working directories unavailable")).toBeNull();

  await user.click(dialog.getByRole("button", { name: "Add directory" }));
  await user.type(
    dialog.getByRole("textbox", {
      name: "Additional server directory 1",
    }),
    "/added{Enter}",
  );
  expect(
    dialog.getByRole("button", { name: "Custom", pressed: true }),
  ).toBeTruthy();
  expect(dialog.queryByText("Working directories unavailable")).toBeNull();
  await user.click(apply);
  act(() => activeNew()[1].doc.getText("text").insert(0, "Keep these choices"));
  flushLocalDraft();
  await waitFor(() => expect(newRows.size).toBe(1));
  expect([...newRows.values()][0]!.defaults).toEqual({
    project_id: "project-one",
    local_roots: ["/project-root", "/added"],
    environment_bindings: bindings,
    default_environment: "build",
  });
});

it("reconciles steering across display pages and preserves mobile Work log inspection scroll", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 700px)",
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const requests: string[] = [];
  // WebUI submissions carry canonical `input_` + 32 hex source IDs.
  const steeringId = `input_${"5".repeat(32)}`;
  const steeringParts = previewInput(steeringId, ["Please use plan B"]);
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/display")) return original(request);
    const cursor = url.searchParams.get("cursor") ?? "latest";
    requests.push(cursor);
    const earlier = cursor === "steps";
    return json(
      displayFixture({
        continuation_id: "initial:one",
        entries: earlier
          ? [
              {
                position: 2,
                message_kind: "request",
                parts: [{ kind: "user", text: "Current prompt" }],
              },
              {
                position: 3,
                message_kind: "response",
                parts: [{ kind: "thinking", text: "Earlier execution work" }],
              },
              { position: 4, message_kind: "request", parts: steeringParts },
              {
                position: 5,
                message_kind: "response",
                parts: [{ kind: "assistant", text: "Earlier progress text" }],
              },
            ]
          : [
              {
                position: 80,
                message_kind: "response",
                parts: [{ kind: "thinking", text: "Recent execution work" }],
              },
              {
                position: 102,
                message_kind: "response",
                parts: [{ kind: "assistant", text: "Current answer" }],
              },
            ],
        turns: [
          {
            turn_id: "current",
            input_position: 2,
            end_position: 103,
            final_position: 102,
            preview: "Current prompt",
          },
        ],
        next_cursor: earlier ? null : "steps",
      }),
    );
  });
  const view = mount(`/threads/${id}`);
  const reader = view.container.querySelector(
    '[class*="reading"]',
  )! as HTMLElement;
  let top = 800;
  let liveGrowth = 0;
  Object.defineProperties(reader, {
    clientHeight: { get: () => 600 },
    scrollHeight: {
      get: () =>
        1400 +
        liveGrowth +
        (reader.textContent?.includes("Earlier progress text") ? 900 : 0),
    },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = value;
      },
    },
  });
  await screen.findByText("Current answer");
  expect(requests).toEqual(["latest"]);
  await act(async () => {
    const draft = drafts.get(id)!;
    draft.localInputs = [
      {
        id: steeringId,
        action: "steer",
        state: "accepted",
        parts: steeringParts,
      },
    ];
    draft.notify();
  });
  expect(screen.getAllByText("Please use plan B")).toHaveLength(1);
  fireEvent.wheel(reader, { deltaY: -100 });
  reader.scrollTop = 40;
  fireEvent.scroll(reader);
  await screen.findByText("Earlier progress text");
  await waitFor(() => expect(drafts.get(id)!.localInputs).toHaveLength(0));
  for (const text of [
    "Earlier progress text",
    "Please use plan B",
    "Current prompt",
    "Current answer",
  ]) {
    expect(screen.getAllByText(text)).toHaveLength(1);
    expect(
      screen.getByText(text).closest("[data-execution-reader]"),
    ).toBeNull();
    expect(screen.getByText(text).closest("[hidden]")).toBeNull();
  }
  expect(
    screen.queryByRole("button", {
      name: "Load earlier messages in this turn",
    }),
  ).toBeNull();
  expect(screen.queryByRole("region", { name: "Work log" })).toBeNull();
  expect(requests).toEqual(["latest", "steps"]);
  const readsBeforeOpeningWorkLog = requests.length;
  const segments = screen.getAllByRole("button", {
    name: /Work log/,
  });
  expect(segments).toHaveLength(2);
  fireEvent.click(segments[1]);
  const recentWork = await screen.findByRole("region", { name: "Work log" });
  fireEvent.click(within(recentWork).getByText("Thought"));
  expect(within(recentWork).getByText("Recent execution work")).toBeTruthy();
  expect(within(recentWork).queryByText("Earlier progress text")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(segments[0]);
  const execution = await screen.findByRole("region", {
    name: "Work log",
  });
  fireEvent.click(within(execution).getByText("Thought"));
  expect(within(execution).getByText("Earlier execution work")).toBeTruthy();
  expect(within(execution).queryByText("Recent execution work")).toBeNull();
  {
    const inspectionTop = reader.scrollTop;
    liveGrowth = 100;
    await act(async () => {
      queries.setQueriesData<{ pages: Schema<"TranscriptPage">[] }>(
        { queryKey: ["thread", id, "history"] },
        (current) =>
          current && {
            ...current,
            pages: current.pages.map((page) => ({
              ...page,
              completion_version: (page.completion_version ?? 0) + 1,
            })),
          },
      );
    });
    expect(reader.scrollTop).toBe(inspectionTop);
    fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }
  fireEvent.click(segments[0]);
  expect(await screen.findByRole("region", { name: "Work log" })).toBe(
    execution,
  );
  expect(requests).toHaveLength(readsBeforeOpeningWorkLog);
});

it("keeps the same open Work log when prepending within its turn and selecting a new checkpoint", async () => {
  const source = `input_${"a".repeat(32)}`;
  const input = {
    position: 0,
    message_kind: "request" as const,
    parts: previewInput(source, ["Long task"]),
  };
  const thought = (position: number, text: string) => ({
    position,
    message_kind: "response" as const,
    parts: [
      { kind: "thinking", text, metadata: { "a13n.work_id": "input-item" } },
    ],
  });
  const earlier = thought(1, "Earlier plan");
  const latest = thought(2, "Inspect this plan");
  const output = (position: number, text: string) => ({
    position,
    message_kind: "response" as const,
    parts: [{ kind: "assistant", text }],
  });
  const progress = output(3, "Current progress");
  const turn = {
    turn_id: "round",
    input_position: 0,
    end_position: 5,
    output_position: 3,
    preview: "Long task",
  };
  const requests: string[] = [];
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/display")) return original(request);
    const replacement = url.searchParams.get("continuation_id") === "C1";
    const cursor = url.searchParams.get("cursor");
    requests.push(replacement ? "C1" : (cursor ?? "latest"));
    return json(
      displayFixture({
        continuation_id: replacement ? "C1" : "initial:one",
        entries: replacement
          ? [input, earlier, latest, progress, output(4, "New progress")]
          : cursor
            ? [input, earlier]
            : [latest, progress],
        turns: [turn],
        next_cursor: replacement || cursor ? null : "older",
      }),
    );
  });
  const view = mount(`/threads/${id}`);
  const reader =
    view.container.querySelector<HTMLElement>('[class*="reading"]')!;
  let top = 800;
  Object.defineProperties(reader, {
    clientHeight: { get: () => 600 },
    scrollHeight: { get: () => 1800 },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = value;
      },
    },
  });
  const message = await screen.findByText("Current progress");
  const toggle = screen.getByRole("button", { name: /Work log/ });
  fireEvent.click(toggle);
  const work = screen.getByRole("region", { name: "Work log" });
  fireEvent.wheel(reader, { deltaY: -100 });
  reader.scrollTop = 40;
  fireEvent.scroll(reader);
  await screen.findByText("Long task");
  expect(screen.getByRole("button", { name: /Work log/ })).toBe(toggle);
  expect(screen.getByRole("region", { name: "Work log" })).toBe(work);
  await act(async () => {
    queries.setQueryData(["thread", id, "detail"], {
      ...threadDetail,
      continuation_id: "C1",
    });
  });
  await screen.findByText("New progress");
  expect(screen.getByText("Current progress")).toBe(message);
  expect(screen.getByRole("region", { name: "Work log" })).toBe(work);
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(requests).toEqual(["latest", "older", "C1"]);
});

it("acknowledges Agent changes without waiting for background detail or refetching saved history", async () => {
  const fetcher = globalThis.fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      if (request.method === "PATCH") {
        writes.push(request.clone());
        const body = await request.json();
        return json({
          ...threadDetail.thread,
          configuration: {
            ...threadDetail.thread.configuration,
            version: 2,
            agent_source: { kind: "agent", id: body.patch.agent_id },
          },
        });
      }
      return fetcher(request);
    }),
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount(`/threads/${id}`);
  await user.click(
    await screen.findByRole("button", { name: "Agent & Model settings" }),
  );
  const agent = () => screen.getByRole("button", { name: "Agent" });
  await waitFor(() => expect(agent().textContent).toContain("Writer"));
  await user.click(agent());
  await user.click(screen.getByRole("button", { name: /Writer.*agent-one/ }));
  await waitFor(() => expect(agent().textContent).toContain("Writer"));
  expect(writes).toHaveLength(0);
  const historyReads = reads.filter((path) => path.endsWith("/display")).length;
  let release!: () => void;
  readPaused = new Promise<void>((resolve) => {
    release = resolve;
  });
  let refresh!: Promise<void>;
  act(() => {
    refresh = queries.invalidateQueries({
      queryKey: ["thread", id, "detail"],
      exact: true,
    });
  });
  try {
    await waitFor(() =>
      expect(queries.getQueryState(["thread", id, "detail"])?.fetchStatus).toBe(
        "fetching",
      ),
    );
    expect((agent() as HTMLButtonElement).disabled).toBe(false);
    await user.click(agent());
    await user.click(
      await screen.findByRole("button", { name: /Reviewer.*agent-two/ }),
    );
    await waitFor(() => expect(agent().textContent).toContain("Reviewer"));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Send" }).title).not.toBe(
        "Updating chat settings…",
      ),
    );
    expect((agent() as HTMLButtonElement).disabled).toBe(false);
    expect(queries.getQueryState(["thread", id, "detail"])?.fetchStatus).toBe(
      "fetching",
    );
    expect(reads.filter((path) => path.endsWith("/display"))).toHaveLength(
      historyReads,
    );
    expect(writes).toHaveLength(1);
    expect(await writes[0].json()).toEqual({
      expected_version: 1,
      patch: { agent_id: "agent-two", default_model_id: null },
    });
  } finally {
    release();
    await act(() => refresh);
  }
  // The old detail response must not roll back the confirmed Agent/version.
  expect(agent().textContent).toContain("Reviewer");
  expect(
    queries.getQueryData<Schema<"ThreadDetail">>(["thread", id, "detail"])
      ?.thread.configuration.version,
  ).toBe(2);
});

it("publishes a saved title before a follow-up read and leaves history untouched", async () => {
  const fetcher = globalThis.fetch;
  const detailPath = `/api/threads/${id}`;
  const detailKey = ["thread", id, "detail"];
  const historyReads = () =>
    reads.filter((path) => path.endsWith("/display")).length;
  const savedTitle = () =>
    queries.getQueryData<Schema<"ThreadDetail">>(detailKey)?.thread.title;
  const renamed = {
    ...threadDetail.thread,
    title: "Renamed immediately",
    metadata_version: 2,
  };
  let published = false;
  let refreshStarted = false;
  let release!: () => void;
  const refreshing = new Promise<void>((resolve) => {
    release = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      if (request.method === "PATCH") {
        writes.push(request.clone());
        published = true;
        return json(renamed);
      }
      if (
        published &&
        request.method === "GET" &&
        new URL(request.url).pathname === detailPath
      ) {
        refreshStarted = true;
        await refreshing;
        return json({ ...threadDetail, thread: renamed });
      }
      return fetcher(request);
    }),
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  try {
    mount(`/threads/${id}?dialog=rename`);
    const title = await screen.findByRole("textbox", { name: "Title" });
    await waitFor(() => {
      expect(historyReads()).toBeGreaterThan(0);
      expect(queries.getQueryState(detailKey)?.fetchStatus).toBe("idle");
    });
    const before = historyReads();
    fireEvent.change(title, { target: { value: "Renamed immediately" } });
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(refreshStarted).toBe(true);
      expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull();
    });
    expect(queries.getQueryState(detailKey)?.fetchStatus).toBe("fetching");
    expect(savedTitle()).toBe("Renamed immediately");
    await act(async () => release());
    await waitFor(() =>
      expect(queries.getQueryState(detailKey)?.fetchStatus).toBe("idle"),
    );
    expect(savedTitle()).toBe("Renamed immediately");
    expect(historyReads()).toBe(before);
  } finally {
    release();
  }
});

it("blocks sending when owner refresh fails despite cached ownership", async () => {
  mount(newConversationPath("project-one", ownerId));
  await fill();
  await screen.findByText("Managed by - Project manager");
  const fetch = vi.mocked(globalThis.fetch);
  const original = fetch.getMockImplementation()!;
  fetch.mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    if (new URL(request.url).pathname === `/api/threads/${ownerId}`)
      return json({ error: { message: "Owner unavailable" } }, 500);
    return original(input, init);
  });
  await act(async () => {
    await queries.invalidateQueries({
      queryKey: ["thread", ownerId, "detail"],
    });
  });
  expect(queries.getQueryData(["thread", ownerId, "detail"])).toBeDefined();
  expect(queries.getQueryState(["thread", ownerId, "detail"])?.status).toBe(
    "error",
  );
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true),
  );
  expect(writes).toHaveLength(0);
});

it("blocks unavailable owners rather than silently creating an independent thread", async () => {
  ownerArchived = true;
  mount(newConversationPath("project-one", ownerId));
  await fill();
  await screen.findByText("Managed by - Project manager");
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  expect(writes).toHaveLength(0);
  const textbox = await screen.findByRole("textbox", { name: "Message" });
  const originalReads = reads.length;
  await act(() => i18n.changeLanguage("zh-CN"));
  await screen.findByText("当前协调者无法用于此项目。请重试，或取消关联。");
  expect(screen.getByRole("textbox", { name: i18n.t("Message") })).toBe(
    textbox,
  );
  expect(textbox.textContent).toBe("Build this");
  expect(screen.getByRole("button", { name: "发送" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(reads).toHaveLength(originalReads);
  expect(writes).toHaveLength(0);
  await act(() => i18n.changeLanguage("en"));
  fireEvent.click(
    screen.getByRole("button", { name: "Remove Coordinator assignment" }),
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Send" })).toHaveProperty(
      "disabled",
      false,
    ),
  );
});

it.each(["promote", "direct"] as const)(
  "keeps a saved ACP selection on manual Send after a cold catalog failure (%s)",
  async (flow) => {
    const draftId = `draft_${"b".repeat(32)}`;
    const acpOptions = {
      scope: "fixture-scope",
      values: { model: "b" },
      labels: { model: "Model B" },
      roles: { model: "model" },
    };
    const defaults = { project_id: "project-one" };
    if (flow === "promote") {
      newRows.set(draftId, draftDetail(draftId, { acp_options: acpOptions }));
    } else {
      const blank = new Y.Doc();
      saveOfflineDraft(
        scope,
        {
          ...offlineInput(draftId),
          defaults,
          acpOptions,
          updateBase64: encode(Y.encodeStateAsUpdate(blank)),
        },
        "default",
      );
      blank.destroy();
    }
    const original = vi.mocked(fetch).getMockImplementation()!;
    const preview = vi.fn();
    const persistedAtPromotion = vi.fn();
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const request =
        input instanceof Request ? input : new Request(input, init);
      const pathname = new URL(request.url).pathname;
      if (pathname === "/api/selectors")
        return json({
          agents: [
            { agent_id: "acp-fixture", kind: "acp_agent", name: "Fixture" },
          ],
          environments: [],
          models: [],
        });
      if (pathname.endsWith("configuration-preview"))
        return json({
          configuration: {
            ...defaults,
            agent_source: { kind: "acp_agent", id: "acp-fixture" },
            environment_profile_id: "environment-native",
          },
        });
      if (pathname === "/api/acp-agents/acp-fixture/options") {
        preview(request.method, await request.clone().json());
        return json(
          {
            error: {
              code: "acp_catalog_unavailable",
              message: "Catalog unavailable",
            },
          },
          409,
        );
      }
      if (pathname === `/api/new-drafts/${draftId}/promote`)
        persistedAtPromotion(newRows.get(draftId)?.acp_options);
      return original(input, init);
    });

    mount(flow === "promote" ? `/drafts/${draftId}` : path);
    await screen.findByRole("region", { name: "Message composer" });
    await waitFor(() =>
      expect(
        queries
          .getQueryCache()
          .findAll({ queryKey: ["new-acp-options"] })
          .some((query) => query.state.status === "error"),
      ).toBe(true),
    );
    expect(preview).toHaveBeenCalledWith(
      "POST",
      expect.objectContaining({ selection: acpOptions }),
    );
    act(() =>
      drafts.get(draftId)!.doc.getText("text").insert(0, "Use Model B"),
    );
    await send();
    await waitFor(() => expect(submittedWrites()).toHaveLength(1));
    if (flow === "promote") {
      expect(promotionWrites()).toHaveLength(1);
      expect(persistedAtPromotion).toHaveBeenCalledExactlyOnceWith(acpOptions);
    } else {
      expect(promotionWrites()).toHaveLength(0);
      expect(new URL(writes[0].url).pathname).toBe("/api/threads");
      expect(await writes[0].json()).toMatchObject({ acp_options: acpOptions });
    }
  },
);

it("shares cached ACP defaults across drafts, separately from overrides, and respects invalidation", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const acpKey = JSON.stringify(["acp-fixture", "project-one", null, null]);
  const baseKey = ["acp-agent-options", acpKey];
  let baseLabel = "Default model first";
  let catalogIncomplete = false;
  let rejectOverride = false;
  let finishChange!: () => void;
  const pendingChange = new Promise<void>(
    (resolve) => (finishChange = resolve),
  );
  const getOptions = vi.fn(() => json(preview("default", {})));
  const postOptions = vi.fn(async () => {
    await pendingChange;
    if (catalogIncomplete) {
      const empty = preview("", {});
      return json({
        ...empty,
        options: [{ ...empty.options[0], choices: [] }],
      });
    }
    return rejectOverride
      ? json(
          {
            error: { code: "acp_option_invalid", message: "Model unavailable" },
          },
          409,
        )
      : json(preview("draft", { model: "draft" }));
  });
  function preview(value: string, selections: Record<string, string>) {
    return {
      scope: "fixture-scope",
      selections,
      options: [
        {
          id: "model",
          name: "Model",
          category: "model",
          value,
          choices: [
            { value: "default", name: baseLabel },
            { value: "draft", name: "Draft model" },
          ],
        },
      ],
    };
  }
  const originalFetch = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const pathname = new URL(request.url).pathname;
    if (pathname === "/api/selectors")
      return json({
        agents: [
          { agent_id: "acp-fixture", kind: "acp_agent", name: "Fixture" },
        ],
        environments: [],
        models: [],
      });
    if (pathname.endsWith("configuration-preview"))
      return json({
        configuration: {
          project_id: "project-one",
          agent_source: { kind: "acp_agent", id: "acp-fixture" },
          environment_profile_id: "environment-native",
        },
      });
    if (pathname === "/api/acp-agents/acp-fixture/options")
      return (await request.clone().json()).selection
        ? postOptions()
        : getOptions();
    return originalFetch(input, init);
  });
  const trigger = () =>
    screen.getByRole("button", { name: "Agent & Model settings" });
  const first = mount();
  await waitFor(() => expect(trigger().textContent).toContain(baseLabel));
  await user.click(trigger());
  await user.click(await screen.findByRole("button", { name: "Model" }));
  await user.click(screen.getByRole("button", { name: "Draft model" }));
  await waitFor(() => expect(postOptions).toHaveBeenCalledOnce());
  // A background default read must not cause a second POST for a confirmed edit.
  await act(async () => queries.invalidateQueries({ queryKey: baseKey }));
  await act(async () => finishChange());
  await waitFor(() => expect(trigger().textContent).toContain("Draft model"));
  const [firstDraftId, firstComposer] = activeNew();
  act(() => firstComposer.doc.getText("text").insert(0, "ACP draft"));
  flushLocalDraft();
  await waitFor(() =>
    expect(newRows.get(firstDraftId)?.acp_options?.values).toEqual({
      model: "draft",
    }),
  );
  expect(postOptions).toHaveBeenCalledOnce();
  expect(getOptions).toHaveBeenCalledTimes(2);
  expect(queries.getQueryData(baseKey)).toEqual(preview("default", {}));

  first.unmount();
  const second = mount();
  await waitFor(() => expect(trigger().textContent).toContain(baseLabel));
  expect(getOptions).toHaveBeenCalledTimes(2);
  expect(postOptions).toHaveBeenCalledOnce();

  second.unmount();
  baseLabel = "Default model after invalidation";
  await queries.invalidateQueries({ queryKey: baseKey });
  expect(getOptions).toHaveBeenCalledTimes(2); // No mounted observer.
  const third = mount();
  await waitFor(() => expect(trigger().textContent).toContain(baseLabel));
  expect(getOptions).toHaveBeenCalledTimes(3);

  third.unmount();
  const overrideKey = ["new-acp-options"];
  queries.removeQueries({ queryKey: overrideKey });
  catalogIncomplete = true;
  mount(`/drafts/${firstDraftId}`);
  await waitFor(() => expect(postOptions).toHaveBeenCalledTimes(2));
  await waitFor(() =>
    expect(queries.isFetching({ queryKey: overrideKey })).toBe(0),
  );
  expect(newRows.get(firstDraftId)?.acp_options?.values).toEqual({
    model: "draft",
  });
  catalogIncomplete = false;
  await act(() => queries.invalidateQueries({ queryKey: overrideKey }));
  await waitFor(() => expect(trigger().textContent).toContain("Draft model"));
  await user.click(trigger());
  expect(getOptions).toHaveBeenCalledTimes(3);
  expect(postOptions).toHaveBeenCalledTimes(3);

  // Reject an explicit edit with a stale scope. The active replay also rejects,
  // so dismissing the failed edit must leave the fresh default catalog visible.
  rejectOverride = true;
  await user.click(await screen.findByRole("button", { name: "Model" }));
  await user.click(screen.getByRole("button", { name: baseLabel }));
  await user.keyboard("{Escape}");
  await user.click(await screen.findByRole("button", { name: "Keep current" }));
  await waitFor(() => expect(trigger().textContent).toContain(baseLabel));
  expect(postOptions).toHaveBeenCalledTimes(5);
  expect(getOptions).toHaveBeenCalledTimes(4);
  await waitFor(() =>
    expect(newRows.get(firstDraftId)?.acp_options).toBeNull(),
  );
}, 15_000);

it("blocks on loading, sign-in, or updates and sends manually after a catalog read fails", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  let resolveOptions!: (response: Response) => void;
  let unavailableReads = 0;
  let optionPostResponse: (() => Promise<Response>) | undefined;
  const originalFetch = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const pathname = new URL(request.url).pathname;
    if (pathname === "/api/selectors")
      return json({
        agents: [
          {
            agent_id: "acp-agy",
            name: "Antigravity",
            kind: "acp_agent",
            preset: "antigravity",
          },
          {
            agent_id: "acp-ready",
            name: "Ready ACP",
            kind: "acp_agent",
            preset: "codex",
          },
          {
            agent_id: "acp-other",
            name: "Other ACP",
            kind: "acp_agent",
            preset: "codex",
          },
        ],
        models: [],
        environments: [
          {
            profile_id: "environment-native",
            name: "Full Control",
            mode: "full-control",
          },
        ],
      });
    if (pathname === "/api/configuration/sources")
      return json({
        sources: [
          {
            resource_kind: "acp_agent",
            relative_path: "acp_agents/agy.yaml",
            resource_ids: ["acp-agy"],
          },
        ],
      });
    if (pathname.endsWith("configuration-preview")) {
      const body = await request.clone().json();
      const selected = body.agent_id || "acp-agy";
      return json({
        configuration: {
          project_id: body.project_id ?? null,
          agent_source: { kind: "acp_agent", id: selected },
          environment_profile_id: "environment-native",
        },
      });
    }
    if (pathname === "/api/acp-agents/acp-agy/options")
      return new Promise<Response>((resolve) => {
        resolveOptions = resolve;
      });
    if (pathname === "/api/acp-agents/acp-ready/options") {
      if ((await request.clone().json()).selection && optionPostResponse)
        return optionPostResponse();
      return json({
        scope: "s1",
        options: [
          {
            id: "model",
            name: "Model",
            category: "model",
            value: "m1",
            choices: [
              { name: "Model 1", value: "m1" },
              { name: "Model 2", value: "m2" },
            ],
          },
        ],
        selections: {},
      });
    }
    if (pathname === "/api/acp-agents/acp-other/options") {
      unavailableReads += 1;
      return json(
        {
          error: {
            code: "acp_catalog_unavailable",
            message: "The Agent did not provide a catalog.",
          },
        },
        409,
      );
    }
    return originalFetch(input, init);
  });

  mount();
  await screen.findByRole("heading", { name: "What can I help with?" });
  const composerRegion = screen.getByRole("region", {
    name: "Message composer",
  });
  const trigger = await screen.findByRole("button", {
    name: "Agent & Model settings",
  });
  await waitFor(() =>
    expect(trigger.querySelector("[data-acp-loading]")).toBeTruthy(),
  );
  // Empty composer stays quiet: no loading banner, Send disabled with title.
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  const send = screen.getByRole("button", {
    name: "Send",
  }) as HTMLButtonElement;
  expect(send.disabled).toBe(true);
  expect(send.title).toBe("Loading Antigravity options…");

  // Typing keeps Send and Enter blocked without adding a banner.
  act(() => activeNew()[1].doc.getText("text").insert(0, "Hello ACP"));
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(send.title).toBe("Loading Antigravity options…");
  expect(screen.queryByText("Refresh chat status before sending.")).toBeNull();
  fireEvent.keyDown(screen.getByRole("textbox", { name: "Message" }), {
    key: "Enter",
  });
  expect(writes).toHaveLength(0);

  await act(async () => {
    resolveOptions(
      json(
        { error: { code: "acp_auth_required", message: "Sign in needed" } },
        409,
      ),
    );
  });
  const authNotice = await within(composerRegion).findByRole("alert");
  expect(authNotice.textContent).toContain(
    "Sign in to Antigravity before sending.",
  );
  expect(
    within(authNotice)
      .getByRole("link", { name: "Open Agent authentication" })
      .getAttribute("href"),
  ).toBe("/settings/source?path=acp_agents%2Fagy.yaml");
  expect(send.disabled).toBe(true);

  expect(
    within(authNotice).queryByRole("button", { name: "Retry" }),
  ).toBeNull();
  await user.click(trigger);
  await user.click(screen.getByRole("button", { name: "Agent" }));
  await user.click(await screen.findByRole("button", { name: /Ready ACP/ }));
  await waitFor(() => expect(send.disabled).toBe(false));
  expect(trigger.querySelector("[data-acp-loading]")).toBeNull();

  // Keep current dismisses the failed option update and unblocks Send.
  let resolveUpdate!: (response: Response) => void;
  optionPostResponse = () =>
    new Promise<Response>((resolve) => {
      resolveUpdate = resolve;
    });
  await user.click(await screen.findByRole("button", { name: "Model" }));
  await user.click(await screen.findByRole("button", { name: "Model 2" }));
  await waitFor(() => expect(send.title).toBe("Updating Ready ACP options…"));
  expect(send.disabled).toBe(true);
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(trigger.querySelector("[data-acp-loading]")).toBeTruthy();
  await act(async () => {
    resolveUpdate(json({ error: { message: "Model quota exhausted" } }, 400));
  });
  const updateNotice = await within(composerRegion).findByRole("alert");
  expect(updateNotice.textContent).toContain(
    "Could not update Ready ACP options.",
  );
  expect(within(updateNotice).getByText("Model quota exhausted")).toBeTruthy();
  expect(send.disabled).toBe(true);

  await user.click(screen.getByRole("button", { name: "Keep current" }));
  await waitFor(() => expect(send.disabled).toBe(false));

  await user.click(trigger);
  await user.click(screen.getByRole("button", { name: "Agent" }));
  await user.click(await screen.findByRole("button", { name: /Other ACP/ }));
  expect(
    await screen.findByText(
      "The ACP Agent did not provide a model catalog. Check the agent service or network.",
    ),
  ).toBeTruthy();
  await waitFor(() => expect(send.disabled).toBe(false));
  expect(trigger.querySelector("[data-acp-loading]")).toBeNull();
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  expect(screen.queryByText("Could not update Ready ACP options.")).toBeNull();
  expect(unavailableReads).toBe(1);
  await user.click(trigger);

  // Promotion stays committed when the first submission is rejected.
  await materialize();
  failure = "submit-reject";
  fireEvent.click(send);
  const newChat = screen.getByRole("region", { name: "New chat" });
  expect(within(newChat).getByText("Sending…").getAttribute("role")).toBe(
    "status",
  );
  await screen.findByText("Chat busy");
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(promotionWrites()).toHaveLength(1);
});

it("blocks during ACP option updates, steers the active receipt, and refreshes when the run action is missing", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  let resolveOptions!: (response: Response) => void;
  let optionReads = 0;
  let putReject!: () => Response;
  const loadedOptions = [
    {
      id: "model",
      name: "Model",
      category: "model",
      value: "m1",
      choices: [
        { name: "Model 1", value: "m1" },
        { name: "Model 2", value: "m2" },
      ],
    },
  ];
  let threadState: Schema<"ThreadDetail"> = {
    ...threadDetail,
    thread: {
      ...threadDetail.thread,
      configuration: {
        ...threadDetail.thread.configuration,
        agent_source: { kind: "acp_agent", id: "acp-agy" },
      },
    },
    available_actions: ["run"],
  };
  focused = {
    epoch: "epoch-acp",
    cutover_sequence: 0,
    thread: threadState,
  };
  const actions: string[] = [];
  let admit!: (response: Response) => void;
  const originalFetch = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const pathname = new URL(request.url).pathname;
    if (
      request.method === "POST" &&
      /\/(steer|cancel|submit)$/.test(pathname)
    ) {
      actions.push(pathname);
      if (actions.length === 1)
        return json({ receipt_id: "receipt-live", accepted: false });
      return new Promise<Response>((resolve) => {
        admit = resolve;
      });
    }
    if (pathname === "/api/selectors")
      return json({
        agents: [
          {
            agent_id: "acp-agy",
            name: "Antigravity",
            kind: "acp_agent",
            preset: "antigravity",
          },
        ],
        models: [],
        environments: [],
      });
    if (pathname === "/api/configuration/sources")
      return json({
        sources: [
          {
            resource_kind: "acp_agent",
            relative_path: "acp_agents/agy.yaml",
            resource_ids: ["acp-agy"],
          },
        ],
      });
    if (pathname === `/api/threads/${id}`) return json(threadState);
    if (pathname === `/api/threads/${id}/acp-commands`) return json([]);
    if (pathname === `/api/threads/${id}/acp-options`) {
      if (request.method === "GET")
        return ++optionReads === 1
          ? new Promise<Response>((resolve) => {
              resolveOptions = resolve;
            })
          : json(loadedOptions);
      if (request.method === "PUT") return putReject();
    }
    return originalFetch(input, init);
  });

  mount(`/threads/${id}`);
  const composerRegion = await screen.findByRole("region", {
    name: "Message composer",
  });
  const send = (await screen.findByRole("button", {
    name: "Send",
  })) as HTMLButtonElement;
  expect(send.disabled).toBe(true);
  expect(send.title).toBe("Loading Antigravity options…");

  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Continue"));
  const trigger = within(composerRegion).getByRole("button", {
    name: "Agent & Model settings",
  });
  expect(trigger.querySelector("[data-acp-loading]")).toBeTruthy();
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(send.disabled).toBe(true);
  expect(send.title).toBe("Loading Antigravity options…");

  await act(async () => {
    resolveOptions(json(loadedOptions));
  });
  await waitFor(() => expect(send.disabled).toBe(false));

  // Failed PUT blocks Send until Keep current resets it.
  putReject = () => json({ error: { message: "Cannot switch model" } }, 409);
  await user.click(
    screen.getByRole("button", { name: "Agent & Model settings" }),
  );
  await user.click(await screen.findByRole("button", { name: "Model" }));
  await user.click(await screen.findByRole("button", { name: "Model 2" }));
  const updateNotice = await within(composerRegion).findByRole("alert");
  expect(updateNotice.textContent).toContain(
    "Could not update Antigravity options.",
  );
  expect(send.disabled).toBe(true);
  fireEvent.click(
    within(updateNotice).getByRole("button", { name: "Keep current" }),
  );
  await waitFor(() => expect(send.disabled).toBe(false));

  // Until the runtime is ready, a draft cannot interrupt the active receipt.
  threadState = {
    ...threadState,
    thread: {
      ...threadState.thread,
      root_activity: {
        state: "running",
        receipt_id: "receipt-live",
        available_actions: ["cancel"],
      },
    },
    available_actions: [],
  };
  await act(async () => {
    queries.setQueryData(["thread", id, "detail"], threadState);
  });
  const steer = (await screen.findByRole("button", {
    name: "Steer",
  })) as HTMLButtonElement;
  expect(steer.disabled).toBe(true);
  await user.click(steer);
  expect(actions).toEqual([]);

  threadState = {
    ...threadState,
    thread: {
      ...threadState.thread,
      root_activity: {
        state: "running",
        receipt_id: "receipt-live",
        available_actions: ["cancel", "steer"],
      },
    },
  };
  await act(async () => {
    queries.setQueryData(["thread", id, "detail"], threadState);
  });
  await waitFor(() => expect(steer.disabled).toBe(false));
  await user.click(steer);
  await waitFor(() =>
    expect(actions).toEqual(["/api/operations/receipt-live/steer"]),
  );
  expect(drafts.get(id)!.doc.getText("text").toString()).toBe("Continue");

  await waitFor(() => expect(steer.disabled).toBe(false));
  await user.click(steer);
  await waitFor(() => expect(actions).toHaveLength(2));
  const waiting = "Accepted, waiting to appear";
  expect(screen.queryByText(waiting)).toBeNull();
  expect(drafts.get(id)!.doc.getText("text").toString()).toBe("Continue");
  await act(async () =>
    admit(json({ receipt_id: "receipt-live", accepted: true })),
  );
  await screen.findByText(waiting);
  expect(drafts.get(id)!.doc.getText("text").toString()).toBe("");

  // Clear the submission feedback before checking the independent idle state.
  act(() => {
    const draft = drafts.get(id)!;
    draft.submission = { kind: "idle" };
    draft.notify();
  });
  // Idle thread missing "run" action shows actionable Refresh chat button.
  threadState = {
    ...threadState,
    thread: {
      ...threadState.thread,
      root_activity: { state: "inactive" },
    },
    available_actions: [],
  };
  await act(async () => {
    queries.setQueryData(["thread", id, "detail"], threadState);
  });
  await screen.findByText(
    "Chat status is unavailable or out of date. Refresh before sending.",
  );
  expect(screen.getByRole("button", { name: "Refresh chat" })).toBeTruthy();
  await screen.findByText("Previous run, delivery unconfirmed");
  expect(screen.queryByText(waiting)).toBeNull();
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
});

it.each([
  [
    "coordinator",
    `/api/threads/${ownerId}`,
    true,
    /The coordinator must be available/,
  ],
] as const)(
  "keeps the new chat composer quiet when the %s read fails during an outage",
  async (_surface, failedPath, assigned, localError) => {
    const original = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (request, init) => {
      if (new URL((request as Request).url).pathname === failedPath)
        throw new TypeError("Connection lost");
      return original(request, init);
    });
    mount(
      newConversationPath("project-one", ownerId),
      false,
      false,
      null,
      async () => {
        throw new NetworkError(null);
      },
    );
    await screen.findByRole("textbox", { name: "Message" });
    act(() =>
      activeNew()[1].doc.getText("text").insert(0, "Retain this prompt"),
    );
    const composer = await screen.findByRole("region", {
      name: "Message composer",
    });
    const send = within(composer).getByRole("button", { name: "Send" });
    expect(send).toHaveProperty("disabled", true);
    expect(send.getAttribute("title")).toBe("Waiting for the connection…");
    expect(within(composer).queryByText(localError)).toBeNull();
    expect(
      within(composer).queryByRole("button", { name: "Retry" }),
    ).toBeNull();
    expect(
      within(composer).getByRole("textbox", { name: "Message" }).textContent,
    ).toContain("Retain this prompt");
    expect(writes).toHaveLength(0);
  },
);

it("saves every local edit, cancels on empty, and creates after 1500ms of nonempty input", async () => {
  mount();
  await screen.findByRole("textbox", { name: "Message" });
  await waitFor(() =>
    expect(screen.getByLabelText(/^Agent: Writer\. Model:/)).toBeTruthy(),
  );
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const [draftId, composer] = activeNew();
  const text = composer.doc.getText("text");
  act(() => text.insert(0, "first edit"));
  const saved = readOfflineDraft(scope, draftId)!;
  const restored = replica(decode(saved.updateBase64));
  expect(values(restored).prompt).toBe("first edit");
  restored.destroy();
  await act(() => vi.advanceTimersByTimeAsync(1499));
  expect(draftWrites).toHaveLength(0);
  act(() => text.delete(0, text.length));
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(draftWrites).toHaveLength(0);
  act(() => text.insert(0, "second edit"));
  await act(() => vi.advanceTimersByTimeAsync(1499));
  expect(draftWrites).toHaveLength(0);
  await act(() => vi.advanceTimersByTimeAsync(1));
  vi.useRealTimers();
  expect(draftWrites).toHaveLength(1);
});

it.each(["blur", "hidden", "route"] as const)(
  "flushes local input on %s without waiting for the timer",
  async (event) => {
    mount();
    await fill();
    const [draftId] = activeNew();
    expect(draftWrites).toHaveLength(0);
    if (event === "blur") flushLocalDraft();
    else if (event === "hidden") {
      vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      act(() => document.dispatchEvent(new Event("visibilitychange")));
    } else fireEvent.click(screen.getByRole("link", { name: "Settings" }));
    await waitFor(() =>
      expect(newRows.get(draftId)?.preview_text).toBe("Build this"),
    );
    expect(draftWrites).toHaveLength(1);
    await waitFor(() =>
      expect(screen.getByLabelText("Location").textContent).toBe(
        event === "route" ? "/settings" : `/drafts/${draftId}`,
      ),
    );
  },
);

it.each([null, "submit-reject"] as const)(
  "sends text directly without a shared room (outcome: %s)",
  async (outcome) => {
    failure = outcome;
    mount();
    await fill();
    const [draftId, composer] = activeNew();
    const threadId = threadIdForNewDraft(draftId);
    await send();
    expect(draftWrites).toHaveLength(0);
    await waitFor(() =>
      expect(screen.getByLabelText("Location").textContent).toBe(
        `/threads/${threadId}`,
      ),
    );
    expect(writes.map((request) => new URL(request.url).pathname)).toEqual([
      "/api/threads",
      `/api/threads/${threadId}/submit`,
    ]);
    expect(await writes[0].json()).toMatchObject({
      thread_id: threadId,
      defaults: { project_id: "project-one" },
    });
    const submission = await submittedWrites()[0].json();
    expect(submission).toMatchObject({
      parts: ["Build this"],
      mode: "normal",
      source_id: expect.any(String),
    });
    expect(submission).not.toHaveProperty("draft");
    expect(draftWrites).toHaveLength(0);
    expect(drafts.get(threadId)).toBe(composer);
    expect(values(composer.doc).prompt).toBe(outcome ? "Build this" : "");
  },
);

it("retains an unknown direct submission across a reload until the user resolves it", async () => {
  failure = "submit";
  mount();
  await fill();
  const [draftId] = activeNew();
  const threadId = threadIdForNewDraft(draftId);
  await send();
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${threadId}`,
    ),
  );
  expect(drafts.get(threadId)?.submission).toMatchObject({ kind: "unknown" });
  expect(drafts.get(threadId)?.localCaptureUnderReview).toBeDefined();
  expect(values(drafts.get(threadId)!.doc).prompt).toBe("Build this");
  const sourceId = (await submittedWrites()[0].json()).source_id;
  expect(readOfflineDraft(scope, draftId)?.directReview?.sourceId).toBe(
    sourceId,
  );
  reload(`/threads/${threadId}`);
  await screen.findByText(
    "Your message may already be sent. Open the chat and check before sending again.",
  );
  expect(
    (await screen.findByRole("textbox", { name: "Shared prompt" })).textContent,
  ).toBe("Build this");
  expect(submittedWrites()).toHaveLength(1);
  fireEvent.click(
    await screen.findByRole("button", { name: "Allow new message" }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "Enable submission" }),
  );
  await waitFor(() => expect(readOfflineDraft(scope, draftId)).toBeNull());
  expect(values(drafts.get(threadId)!.doc).prompt).toBe("Build this");
  expect(submittedWrites()).toHaveLength(1);
});

it.each(["exists", "lost"] as const)(
  "reads the deterministic Chat without replaying Send when create %s",
  async (outcome) => {
    directCreate = outcome;
    mount();
    await fill();
    const [draftId, composer] = activeNew();
    const threadId = threadIdForNewDraft(draftId);
    await send();
    await waitFor(() =>
      expect(screen.getByLabelText("Location").textContent).toBe(
        `/threads/${threadId}`,
      ),
    );
    expect(reads).toContain(`/api/threads/${threadId}`);
    expect(submittedWrites()).toHaveLength(0);
    expect(draftWrites).toHaveLength(0);
    expect(values(composer.doc).prompt).toBe("Build this");
  },
);

it("recovers an unresolved create with staged files and preserves the destination composer without replaying Send", async () => {
  directCreate = "lost";
  directReadFailure = true;
  const view = mount();
  await fill();
  const [draftId, composer] = activeNew();
  const threadId = threadIdForNewDraft(draftId);
  await send();
  await waitFor(() => expect(composer.submission.kind).toBe("rejected"));
  expect(reads).toContain(`/api/threads/${threadId}`);
  directReadFailure = false;
  const cached = new ThreadDraft();
  cached.doc.getText("text").insert(0, "Existing reply");
  drafts.set(threadId, cached);
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {
    target: {
      files: [new File(["notes"], "notes.txt", { type: "text/plain" })],
    },
  });
  await send();
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${threadId}`,
    ),
  );
  expect(
    writes.filter(
      (request) => new URL(request.url).pathname === "/api/threads",
    ),
  ).toHaveLength(1);
  expect(submittedWrites()).toHaveLength(0);
  expect(draftWrites).toHaveLength(0);
  expect(drafts.get(threadId)).toBe(cached);
  expect(values(cached.doc).prompt).toContain("Existing reply");
  expect(values(cached.doc).prompt).toContain("Build this");
  await waitFor(() =>
    expect(
      writes.some(
        (request) =>
          new URL(request.url).pathname ===
          `/api/threads/${threadId}/attachments`,
      ),
    ).toBe(true),
  );
});

it("materializes once without replacing the focused editor and uploads before promoting and sending", async () => {
  paused = new Promise<void>((resolve) => {
    releaseUpload = resolve;
  });
  const view = mount();
  const editor = await screen.findByRole("textbox", { name: "Message" });
  const [draftId, composer] = activeNew();
  editor.focus();
  act(() => composer.doc.getText("text").insert(0, "  "));
  expect(draftWrites).toHaveLength(0);
  act(() => composer.doc.getText("text").insert(0, "Build this"));
  expect(draftWrites).toHaveLength(0);
  expect(screen.getByLabelText("Location").textContent).toBe("/new");
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {
    target: {
      files: [new File(["notes"], "notes.txt", { type: "text/plain" })],
    },
  });
  await screen.findByRole("button", { name: "notes.txt - ready to upload" });
  expect(draftWrites).toHaveLength(1);
  act(() => composer.doc.getText("text").insert(0, "Please "));
  await act(async () => releaseUpload!());
  expect(await screen.findByRole("textbox", { name: "Shared prompt" })).toBe(
    editor,
  );
  expect(document.activeElement).toBe(editor);
  expect(screen.getByLabelText("Location").textContent).toBe(
    `/drafts/${draftId}`,
  );
  await waitFor(() =>
    expect(
      writes.some((request) =>
        new URL(request.url).pathname.endsWith("/attachments"),
      ),
    ).toBe(true),
  );
  await send();
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(writes.map((request) => new URL(request.url).pathname)).toEqual([
    `/api/new-drafts/${draftId}/attachments`,
    `/api/new-drafts/${draftId}/promote`,
    `/api/threads/${id}/submit`,
  ]);
  expect(drafts.get(id)).toBe(composer);
  const submitted = await submittedWrites()[0].json();
  expect(submitted.draft.draft_id).toBe(draftId);
  expect(submitted.source_id).toBe(
    (await promotionWrites()[0].json()).source_id,
  );
  expect(
    submitted.parts
      .filter((part: unknown) => typeof part === "string")
      .join(""),
  ).toContain("Please Build this");
  expect(submitted.parts).toContainEqual({ attachment_id: "attachment-one" });
});

it("keeps a Project's draft independent when another Project's plus opens a blank composer", async () => {
  mount(path, true);
  await fill();
  const [draftId, composer] = activeNew();
  flushLocalDraft();
  await screen.findByRole("textbox", { name: "Shared prompt" });
  fireEvent.click(
    screen.getByRole("button", { name: "New chat in Second project" }),
  );
  await screen.findByRole("textbox", { name: "Message" });
  expect(values(activeNew()[1].doc).prompt).toBe("");
  expect(
    screen.getByRole("combobox", { name: "Project" }).textContent,
  ).toContain("Second project");
  expect(activeNew()[0]).not.toBe(draftId);
  expect(values(composer.doc).prompt).toBe("Build this");
  expect(draftWrites).toHaveLength(1);
});

it("shows a compact preview under the composer, expands at most five matching drafts, and hides when typing", async () => {
  const firstId = `draft_${"d".repeat(32)}`;
  newRows.set(
    firstId,
    draftDetail(firstId, { preview_text: "First saved draft" }),
  );
  mount();
  expect(
    await screen.findByRole("link", { name: /First saved draft.*Continue/ }),
  ).toHaveProperty("pathname", `/drafts/${firstId}`);
  fireEvent.click(screen.getByRole("button", { name: "Discard" }));
  await waitFor(() =>
    expect(screen.queryByRole("link", { name: /Continue/ })).toBeNull(),
  );
  expect(screen.queryByRole("alertdialog")).toBeNull();
  for (let index = 0; index < 6; index++) {
    const draftId = `draft_${String(index).repeat(32)}`;
    newRows.set(
      draftId,
      draftDetail(draftId, {
        preview_text: `Saved draft number ${index}`,
        updated_at: `2026-12-10T20:00:0${index}Z`,
      }),
    );
  }
  newRows.set(
    firstId,
    draftDetail(firstId, {
      defaults: { project_id: "project-two" },
      preview_text: "Different project",
    }),
  );
  await act(() => queries.invalidateQueries({ queryKey: ["new-drafts"] }));
  const toggle = await screen.findByRole("button", { name: "6 drafts" });
  expect(
    screen.getByRole("link", { name: /Saved draft number 5.*Continue/ }),
  ).toBeTruthy();
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByRole("link", { name: "View all" })).toBeNull();
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  expect(
    screen.getAllByRole("button", { name: /^Discard draft: Saved draft/ }),
  ).toHaveLength(5);
  expect(screen.queryByRole("link", { name: /Different project/ })).toBeNull();
  expect(screen.getByRole("link", { name: "View all" })).toHaveProperty(
    "search",
    "?project=project-one",
  );
  act(() => activeNew()[1].doc.getText("text").insert(0, "Another task"));
  expect(screen.queryByRole("link", { name: /Continue|View all/ })).toBeNull();
});

it("opens a saved draft from its preview and omits the toolbar discard for an empty room", async () => {
  const draftId = `draft_${"d".repeat(32)}`;
  newRows.set(
    draftId,
    draftDetail(draftId, { preview_text: "Saved in another tab" }),
  );
  mount();
  fireEvent.click(await screen.findByText("Saved in another tab"));
  await screen.findByRole("textbox", { name: "Shared prompt" });
  expect(screen.getByLabelText("Location").textContent).toBe(
    `/drafts/${draftId}`,
  );
  expect(screen.queryByRole("button", { name: "Discard draft" })).toBeNull();
});

it("applies a peer conversion frame without losing unacknowledged edits or submitting", async () => {
  mount();
  await fill();
  const [draftId, composer] = activeNew();
  flushLocalDraft();
  await waitFor(() => expect(composer.synchronized).toBe(true));
  suppressAcknowledgement = true;
  act(() => {
    composer.doc
      .getText("text")
      .insert(composer.doc.getText("text").length, " plus my edits");
    terminalFrames.get(draftId)!(id);
  });
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(drafts.get(id)).toBe(composer);
  expect(values(composer.doc).prompt).toBe("Build this plus my edits");
  expect(writes).toHaveLength(0);
});

it.each(["claimed by a peer", "acknowledgement lost"] as const)(
  "does not submit when promotion is %s",
  async (outcome) => {
    promotionWon = outcome !== "claimed by a peer";
    failure = promotionWon ? "create" : null;
    mount();
    await fill();
    const [, composer] = activeNew();
    await materialize();
    await send();
    await waitFor(() =>
      expect(screen.getByLabelText("Location").textContent).toBe(
        `/threads/${id}`,
      ),
    );
    expect(drafts.get(id)).toBe(composer);
    expect(values(composer.doc).prompt).toBe("Build this");
    expect(promotionWrites()).toHaveLength(1);
    expect(submittedWrites()).toHaveLength(0);
  },
);

it("refetches a settings conflict without replacing edited text", async () => {
  mount();
  await fill();
  const [draftId, composer] = activeNew();
  flushLocalDraft();
  await screen.findByRole("textbox", { name: "Shared prompt" });
  newRows.set(draftId, {
    ...newRows.get(draftId)!,
    config_version: 2,
    defaults: { project_id: null },
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Project" }));
  await user.click(screen.getByRole("option", { name: "Second project" }));
  await screen.findByText(
    "Draft settings changed elsewhere. Review them before sending.",
  );
  expect(
    screen.getByRole("combobox", { name: "Project" }).textContent,
  ).toContain("Without a project");
  expect(values(composer.doc).prompt).toBe("Build this");
  expect(await draftWrites[1].json()).toMatchObject({
    expected_version: 1,
    defaults: { project_id: "project-two" },
  });
});

it("restores offline input from sessionStorage and materializes the retained identity after recovery", async () => {
  let online = false;
  vi.spyOn(window.navigator, "onLine", "get").mockImplementation(() => online);
  const first = mount(path, false, false, null, true);
  await fill();
  const [draftId] = activeNew();
  expect(readOfflineDraft(scope, draftId)?.defaults.project_id).toBe(
    "project-one",
  );
  expect(draftWrites).toHaveLength(0);
  first.unmount();
  drafts.clear();
  const second = mount(path, false, false, null, true);
  expect(
    (await screen.findByRole("textbox", { name: "Message" })).textContent,
  ).toBe("Build this");
  expect(activeNew()[0]).toBe(draftId);
  online = true;
  act(() => window.dispatchEvent(new Event("online")));
  await waitFor(
    () =>
      expect(screen.getByLabelText("Location").textContent).toBe(
        `/drafts/${draftId}`,
      ),
    { timeout: 2500 },
  );
  await waitFor(() => expect(readOfflineDraft(scope, draftId)).toBeNull());
  expect(draftWrites).toHaveLength(1);
  second.unmount();
});

it("materializes an offline draft after the user has left its editor", async () => {
  let online = false;
  vi.spyOn(window.navigator, "onLine", "get").mockImplementation(() => online);
  mount(path, true, false, null, true);
  await fill();
  const [draftId] = activeNew();
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe("/settings"),
  );
  expect(readOfflineDraft(scope, draftId)).not.toBeNull();
  expect(draftWrites).toHaveLength(0);

  online = true;
  act(() => window.dispatchEvent(new Event("online")));
  expect(
    await screen.findByRole("link", { name: /^Drafts\s*1$/ }),
  ).toBeTruthy();
  expect(newRows.get(draftId)?.preview_text).toBe("Build this");
  expect(readOfflineDraft(scope, draftId)).toBeNull();
  expect(screen.getByLabelText("Location").textContent).toBe("/settings");
  expect(draftWrites).toHaveLength(1);
});

it("imports an unattempted legacy slot outside New chat and clears the old key after acknowledgement", async () => {
  const legacyId = `thread_${"f".repeat(32)}`;
  const doc = replica();
  doc.getText("text").insert(0, "Legacy input");
  localStorage.setItem(
    "a13n-harness-ui.new-draft",
    JSON.stringify({
      version: 1,
      threadId: legacyId,
      defaults: { project_id: "project-two" },
      update: encode(Y.encodeStateAsUpdate(doc)),
    }),
  );
  doc.destroy();
  mount("/settings");
  await waitFor(() =>
    expect(localStorage.getItem("a13n-harness-ui.new-draft")).toBeNull(),
  );
  const draftId = legacyId.replace("thread_", "draft_");
  expect(newRows.get(draftId)).toMatchObject({
    defaults: { project_id: "project-two" },
    preview_text: "Legacy input",
  });
  expect(draftWrites).toHaveLength(1);
  expect(screen.getByLabelText("Location").textContent).toBe("/settings");
});

it.each([false, true])(
  "reconciles uncertain legacy input with a Thread (exists: %s)",
  async (exists) => {
    readMissing = !exists;
    const local = replica();
    local.getText("text").insert(0, "Unresolved legacy text");
    const key = "a13n-harness-ui.new-draft";
    const raw = JSON.stringify({
      version: 1,
      threadId: id,
      attempted: true,
      submission: "unknown",
      update: encode(Y.encodeStateAsUpdate(local)),
    });
    local.destroy();
    localStorage.setItem(key, raw);
    mount();
    if (exists) {
      expect(
        (await screen.findByRole("link", { name: "Open chat" })).getAttribute(
          "href",
        ),
      ).toBe(`/threads/${id}?compose=1`);
      expect(localStorage.getItem(key)).toBe(raw);
      expect(draftWrites).toEqual([]);
      fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
      expect(screen.queryByRole("link", { name: "Open chat" })).toBeNull();
    } else {
      await waitFor(() => expect(localStorage.getItem(key)).toBeNull());
      expect(newRows.get(id.replace("thread_", "draft_"))?.preview_text).toBe(
        "Unresolved legacy text",
      );
      expect(draftWrites).toHaveLength(1);
      expect(screen.queryByRole("link", { name: "Open chat" })).toBeNull();
    }
    expect(reads).toContain(`/api/threads/${id}`);
    expect(localStorage.getItem(key)).toBeNull();
  },
);

function offlineInput(draftId: string, configDirty = false) {
  const local = new ThreadDraft();
  local.doc.getText("text").insert(0, "Offline input");
  const input = {
    draftId,
    defaults: { project_id: "project-two" },
    coordinator: false,
    configDirty,
    updateBase64: encode(Y.encodeStateAsUpdate(local.doc)),
    optionsUpdateBase64: encode(Y.encodeStateAsUpdate(local.optionsDoc)),
  };
  local.doc.destroy();
  local.optionsDoc.destroy();
  return input;
}

it("keeps the active offline editor when a failed setup read later resolves the Host scope", async () => {
  let failSetup = true;
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request, init) => {
    if (
      failSetup &&
      new URL((request as Request).url).pathname === "/api/setup"
    )
      return json({ error: { message: "Setup unavailable" } }, 503);
    return original(request, init);
  });
  vi.spyOn(window.navigator, "onLine", "get").mockReturnValue(false);
  const remembered = `draft_${"f".repeat(32)}`;
  saveOfflineDraft(scope, offlineInput(remembered), "default");
  mount(path, false, false, null, true);
  await fill();
  const [current, composer] = activeNew();
  expect(current).not.toBe(remembered);
  expect(readOfflineDraft(scope, current)).toBeNull();

  failSetup = false;
  await act(() => queries.invalidateQueries({ queryKey: ["setup"] }));
  await waitFor(() => expect(readOfflineDraft(scope, current)).not.toBeNull());
  expect(activeNew()).toEqual([current, composer]);
  expect(
    (await screen.findByRole("textbox", { name: "Message" })).textContent,
  ).toBe("Build this");
  expect(readOfflineDraft(scope, remembered)?.draftId).toBe(remembered);
});

it("only replays detached drafts belonging to the current Host", async () => {
  const current = `draft_${"e".repeat(32)}`;
  const other = `draft_${"f".repeat(32)}`;
  saveOfflineDraft(scope, offlineInput(current));
  saveOfflineDraft("another-instance", offlineInput(other));
  mount("/settings");
  await waitFor(() => expect(readOfflineDraft(scope, current)).toBeNull());
  expect([...newRows.keys()]).toEqual([current]);
  expect(readOfflineDraft("another-instance", other)?.draftId).toBe(other);
});

it.each([false, true])(
  "saves dirty offline settings with CAS after loading the server draft (opened: %s)",
  async (opened) => {
    const draftId = `draft_${"e".repeat(32)}`;
    saveOfflineDraft(
      scope,
      { ...offlineInput(draftId, true), materialized: opened },
      "default",
    );
    newRows.set(draftId, draftDetail(draftId));
    mount(opened ? `/drafts/${draftId}` : path);
    await waitFor(
      () =>
        expect(newRows.get(draftId)?.defaults?.project_id).toBe("project-two"),
      { timeout: 2500 },
    );
    const edit = draftWrites.find((request) => request.method === "PATCH");
    expect(await edit?.json()).toMatchObject({
      expected_version: 1,
      defaults: { project_id: "project-two" },
    });
    expect(draftWrites.some((request) => request.method === "POST")).toBe(
      !opened,
    );
    await waitFor(() => expect(readOfflineDraft(scope, draftId)).toBeNull());
  },
);

it("redirects an already-converted draft without replacing its cached Thread composer", async () => {
  const draftId = `draft_${"e".repeat(32)}`;
  const target = new ThreadDraft();
  target.doc.getText("text").insert(0, "Existing reply");
  const retainedInputs = target.localInputs;
  const retainedUploads = target.uploads;
  drafts.set(id, target);
  newRows.set(draftId, draftDetail(draftId, { converted_thread_id: id }));
  mount(`/drafts/${draftId}`);
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(drafts.get(id)).toBe(target);
  expect(values(target.doc).prompt).toBe("Existing reply");
  expect(target.localInputs).toBe(retainedInputs);
  expect(target.uploads).toBe(retainedUploads);
});

it("waits for unsent replies and retries both requests when that list fails", async () => {
  replyError = true;
  let release!: () => void;
  replyPause = new Promise<void>((resolve) => {
    release = resolve;
  });
  mount("/drafts");
  expect(await screen.findByText("Loading drafts…")).toBeTruthy();
  expect(screen.queryByText("No drafts")).toBeNull();
  act(release);
  await screen.findByText("Replies unavailable");
  expect(screen.queryByText("No drafts")).toBeNull();
  replyError = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText("No drafts");
  for (const route of ["/api/drafts", "/api/new-drafts"])
    expect(reads.filter((read) => read === route)).toHaveLength(2);
});

it("counts the active new-chat draft only after leaving it and keeps the empty Drafts shortcut after discard", async () => {
  mount(path, true);
  await fill();
  expect(screen.queryByRole("link", { name: /^Drafts/ })).toBeNull();
  const [draftId] = activeNew();
  await materialize();
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/drafts/${draftId}`,
    ),
  );
  await waitFor(() =>
    expect(
      queries
        .getQueryData<Schema<"NewDraftSummary">[]>(["new-drafts"])
        ?.some((draft) => draft.draft_id === draftId),
    ).toBe(true),
  );
  expect(screen.queryByRole("link", { name: /^Drafts/ })).toBeNull();
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  fireEvent.click(await screen.findByRole("link", { name: /^Drafts\s*1$/ }));
  expect(
    await screen.findByRole("link", { name: /Build this.*New chat/ }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Discard" }));
  await screen.findByText("No drafts");
  expect(
    screen.getByRole("link", { name: "Drafts" }).getAttribute("aria-current"),
  ).toBe("page");
});

it("shows the Drafts count and aggregates replies and new chats with one-click discard", async () => {
  const draftId = `draft_${"b".repeat(32)}`;
  mount("/drafts", true);
  await screen.findByText("No drafts");
  expect(
    screen.getByRole("link", { name: "Drafts" }).getAttribute("aria-current"),
  ).toBe("page");
  newRows.set(
    draftId,
    draftDetail(draftId, { preview_text: "Draft note", attachment_count: 2 }),
  );
  ownerRows.push({
    ...threadDetail.thread,
    thread_id: ownerId,
    hidden: true,
    title: "Hidden App Thread",
  });
  replies = [id, "thread_bot", ownerId].map((thread_id) => ({
    thread_id,
    draft_id: "draft-reply",
    unsent_since: "2026-12-11T01:00:00Z",
  }));
  await act(async () => {
    await queries.invalidateQueries({ queryKey: ["new-drafts"] });
    await queries.invalidateQueries({ queryKey: ["unsent-drafts"] });
  });
  expect(
    await screen.findByRole("link", { name: /^Drafts\s*3$/ }),
  ).toBeTruthy();
  expect(
    await screen.findByRole("link", {
      name: /Saved conversation.*Unsent reply/,
    }),
  ).toHaveProperty("search", "?compose=1");
  expect(
    screen.getByRole("link", { name: /Bot.*Unsent reply/ }),
  ).toHaveProperty("pathname", "/bot");
  expect(screen.getByRole("link", { name: /Draft note/ })).toHaveProperty(
    "pathname",
    `/drafts/${draftId}`,
  );
  expect(screen.queryByText("Hidden App Thread")).toBeNull();
  expect(
    screen.getByRole("link", { name: /Draft note/ }).textContent,
  ).toContain("2 attachments");
  const time = within(
    screen.getByRole("link", { name: /Saved conversation.*Unsent reply/ }),
  ).getByText(/\d/, { selector: "time" });
  expect(time.getAttribute("title")).toMatch(/^Unsent since /);
  fireEvent.click(screen.getByRole("button", { name: "Discard" }));
  expect(
    await screen.findByRole("link", { name: /^Drafts\s*2$/ }),
  ).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Draft note/ })).toBeNull();
});

it("disables only the row with a discard in progress", async () => {
  let release!: () => void;
  discardPause = new Promise<void>((resolve) => {
    release = resolve;
  });
  for (const label of ["a", "b"])
    newRows.set(
      `draft_${label.repeat(32)}`,
      draftDetail(`draft_${label.repeat(32)}`, {
        preview_text: `Chat ${label}`,
      }),
    );
  mount("/drafts");
  const [first, second] = await screen.findAllByRole("button", {
    name: "Discard",
  });
  fireEvent.click(first!);
  await waitFor(() => expect(first).toHaveProperty("disabled", true));
  expect(second).toHaveProperty("disabled", false);
  act(release);
  await waitFor(() =>
    expect(screen.getAllByRole("button", { name: "Discard" })).toEqual([
      second,
    ]),
  );
});

it("keeps App project context when New chat materializes into a draft URL", async () => {
  mount(path, false, false, null, false, true);
  const project = await screen.findByLabelText("App project");
  await waitFor(() =>
    expect(project.textContent?.trim()).toBe("project-one Example project"),
  );
  await fill();
  flushLocalDraft();
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/drafts/${activeNew()[0]}`,
    ),
  );
  expect(project.textContent?.trim()).toBe("project-one Example project");
});

it("keeps worker drafts out of Project groups across pages", async () => {
  const draftId = `draft_${"d".repeat(32)}`;
  newRows.set(
    draftId,
    draftDetail(draftId, {
      coordinator_thread_id: ownerId,
      preview_text: "Worker draft",
    }),
  );
  ownerRows.push({
    ...threadDetail.thread,
    thread_id: ownerId,
    role: "coordinator",
    title: "Off-page coordinator",
  });
  recent = {
    rows: Array.from({ length: 5 }, (_, index) => ({
      project_name: "Example project",
      agent_name: "Default agent",
      environment_name: "Full Control",
      thread: {
        ...threadDetail.thread,
        thread_id: `thread_${String(index).repeat(32)}`,
        title: `Recent chat ${index}`,
      },
    })),
    next_cursor: "page-two",
  };
  mount("/settings", true);
  fireEvent.click(
    await screen.findByRole("button", { name: "Example project" }),
  );
  const project = within(
    screen.getByRole("region", { name: "Example project" }),
  );
  await project.findByRole("link", { name: "Recent chat 0" });
  expect(project.queryByRole("link", { name: "Worker draft" })).toBeNull();
  expect(
    project.queryByRole("link", { name: /Off-page coordinator/ }),
  ).toBeNull();
  fireEvent.click(
    project.getByRole("button", { name: "Show more chats in Example project" }),
  );
  expect(
    await project.findByRole("link", { name: /Off-page coordinator/ }),
  ).toBeTruthy();
  expect(project.queryByRole("link", { name: "Worker draft" })).toBeNull();
});

it("shows drafts in the dedicated list, not inline with Project conversations", async () => {
  for (let index = 0; index < 4; index++) {
    const draftId = `draft_${String(index).repeat(32)}`;
    newRows.set(
      draftId,
      draftDetail(draftId, { preview_text: `Draft number ${index}` }),
    );
  }
  mount("/settings", true);
  fireEvent.click(
    await screen.findByRole("button", { name: "Example project" }),
  );
  const project = within(
    await screen.findByRole("region", { name: "Example project" }),
  );
  expect(
    project.queryAllByRole("link", { name: /^Draft number/ }),
  ).toHaveLength(0);
  fireEvent.click(await screen.findByRole("link", { name: /Drafts.*4/ }));
  expect(
    await screen.findAllByRole("link", { name: /^Draft number/ }),
  ).toHaveLength(4);
});

it.each(["cancelled", "failed"] as const)(
  "keeps copy, time and branch for a %s last display turn",
  async (status) => {
    const original = vi.mocked(fetch).getMockImplementation()!;
    const time = "2026-09-16T12:30:00Z";
    const source = "terminal-checkpoint";
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const detail: Schema<"ThreadDetail"> = {
      ...threadDetail,
      continuation_id: source,
      thread: {
        ...threadDetail.thread,
        role: "ordinary",
        last_execution: {
          execution_id: "latest",
          status,
          submitted_at: "2026-09-16T12:29:00Z",
          completed_at: time,
        },
      },
    };
    focused = { epoch: "epoch-one", cutover_sequence: 0, thread: detail };
    vi.mocked(fetch).mockImplementation(async (request) => {
      const url = new URL((request as Request).url);
      if (url.pathname === `/api/threads/${id}`) return json(detail);
      if (url.pathname.endsWith("/branch-points"))
        return json({
          source,
          points: { terminal: { branch: true, edit: false } },
        });
      if (url.pathname.endsWith("/display"))
        return json({
          continuation_id: source,
          completion_version: 1,
          position: { attempt: 1, sequence: 3 },
          items: [
            displayItem("prompt", 1, "text_message", {
              role: "user",
              text: "Question",
            }),
            displayItem("partial", 2, "text_message", {
              role: "assistant",
              text: "Last saved prose",
            }),
            displayItem("terminal", 3, "observation", {
              type: status === "failed" ? "RUN_ERROR" : "RUN_FINISHED",
              message: "Run failed",
            }),
          ],
          turns: [
            {
              turn_id: "terminal",
              input_ordinal: 1,
              end_ordinal: 4,
              output_ordinal: 2,
              preview: "Question",
            },
          ],
        });
      return original(request);
    });
    mount(`/threads/${id}`);
    const branch = await screen.findByRole<HTMLButtonElement>("button", {
      name: "Branch in new chat",
    });
    await waitFor(() => expect(branch.disabled).toBe(false));
    const footer = branch.parentElement!;
    expect(footer.querySelector("time")?.dateTime).toBe(
      new Date(time).toISOString(),
    );
    fireEvent.click(
      within(footer).getByRole("button", { name: "Copy message" }),
    );
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith("Last saved prose"),
    );
  },
);
