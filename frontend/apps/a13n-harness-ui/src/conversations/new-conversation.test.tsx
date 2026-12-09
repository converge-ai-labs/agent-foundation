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
import userEvent from "@testing-library/user-event";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Y from "yjs";
import { EditorView } from "@codemirror/view";
import { GuestAccessContext, TransportContext } from "../transport/context";
import { createTransport, NetworkError } from "../transport/client";
import { ConnectivityContext } from "../shell/connection";
import { recoverQueries } from "../transport/query-recovery";
import { Realtime } from "../transport/realtime";
import { ComposerDrafts } from "./composer";
import { previewInput } from "./local-input";
import { ThreadDraft, decode, encode, replica, values } from "./draft";
import {
  NewConversationDrafts,
  NewConversationPage,
  newConversationPath,
} from "./new-conversation";
import { NewDraftStore } from "./new-draft";
import { i18n } from "../i18n";
import { recordAudio } from "./dictation-audio";

vi.mock("./dictation-audio", () => ({
  recordAudio: vi.fn(),
  encodeAudio: async () => "test-audio",
}));
import { ConversationPage } from "./conversation";
import { ConversationNavigation } from "./navigation";
import { ChatSearchProvider } from "./chat-search";
import { LiveThreadsProvider } from "./live-threads";
import type { Schema } from "../transport/client";

const id = `thread_${"a".repeat(32)}`;
const path = newConversationPath("project-one");
const ownerId = `thread_${"c".repeat(32)}`;
let ownerArchived = false;
let createdOwner: string | undefined;
let writes: Request[];
let reads: string[];
let failure: "create" | "submit" | "reject" | "submit-reject" | null;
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
let dictationEnabled = false;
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
  savedConfiguration = { ...threadDetail.thread.configuration };
  reads = [];
  ownerArchived = false;
  createdOwner = undefined;
  failure = null;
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
  dictationEnabled = false;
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
              thread: createdOwner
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
                  },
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
  const initial = creations.get(drafts);
  drafts.delete(initial.threadId);
  initial.threadId = id;
  drafts.set(id, initial.composer);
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
  const serverDrafts = new Map<string, { input: Y.Doc; options: Y.Doc }>();
  vi.spyOn(ThreadDraft.prototype, "connect").mockImplementation(function (
    this: ThreadDraft,
    _transport,
    threadId,
  ) {
    let active = true;
    const server = serverDrafts.get(threadId) ?? {
      input: new Y.Doc(),
      options: new Y.Doc(),
    };
    serverDrafts.set(threadId, server);
    const acknowledge = () =>
      queueMicrotask(() => {
        if (active && !this.synchronized) {
          Y.applyUpdate(server.input, Y.encodeStateAsUpdate(this.doc));
          Y.applyUpdate(server.options, Y.encodeStateAsUpdate(this.optionsDoc));
          this.receive({
            draft_id: "draft-one",
            participant_id: "participant-one",
            participants: {},
            update_base64: encode(Y.encodeStateAsUpdate(server.input)),
            options_update_base64: encode(
              Y.encodeStateAsUpdate(server.options),
            ),
          });
        }
      });
    this.doc.on("update", acknowledge);
    this.optionsDoc.on("update", acknowledge);
    acknowledge();
    return {
      presence() {},
      close: () => {
        active = false;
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
        if (pathname === "/api/projects")
          return json([
            { project_id: "project-one", name: "Example project", roots: [] },
            { project_id: "project-two", name: "Second project", roots: [] },
          ]);
        if (pathname === "/api/setup") return json({ needed: false });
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
            ...(dictationEnabled ? { dictation: { context_words: 2000 } } : {}),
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
        if (pathname === "/api/threads/activity")
          return json({ rows: [], active_rows: [], total: 0 });
        if (pathname.startsWith("/api/operations/"))
          return json({
            receipt: { receipt_id: "receipt-one", thread_id: id },
            status: "completed",
          });
        if (pathname === `/api/threads/${id}/transcript`) {
          await historyPaused;
          return json({
            continuation_id: "initial:one",
            entries: [],
            next_cursor: null,
          });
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
      if (pathname === "/api/dictation") return json({ text: "Example names" });
      if (pathname === "/api/threads") {
        createdOwner = (await request.clone().json()).coordinator_thread_id;
        await paused;
        if (failure === "create")
          throw new TypeError("Creation acknowledgement lost");
        if (failure === "reject")
          return json({ error: { message: "Configuration not ready" } }, 400);
        return json({
          thread_id: id,
          ...(createdOwner
            ? { role: "worker", coordinator_thread_id: createdOwner }
            : {}),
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
        return json({ thread_id: id, receipt_id: "receipt-one" });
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
function mount(
  initial = path,
  sidebar = false,
  coordinatorByDefault = false,
  guest: Schema<"ShareAccess"> | null = null,
  recover: boolean | (() => Promise<() => void>) = false,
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
                  {sidebar && (
                    <ChatSearchProvider>
                      <ConversationNavigation />
                    </ChatSearchProvider>
                  )}
                  <Link to="/settings">Settings</Link>
                  <Link to={initial}>Return to draft</Link>
                  <Link to="/">Home</Link>
                  <Link to={newConversationPath("project-two")}>
                    New in second project
                  </Link>
                  <Link to={newConversationPath()}>New without project</Link>
                  <Location />
                  <Routes>
                    <Route
                      path="/new"
                      element={
                        <NewConversationPage
                          coordinatorByDefault={coordinatorByDefault}
                          profile={{ display_name: "Test", color: "#000000" }}
                          unauthorized={() => {}}
                        />
                      }
                    />
                    <Route
                      path="/"
                      element={
                        <NewConversationPage
                          coordinatorByDefault={coordinatorByDefault}
                          profile={{ display_name: "Test", color: "#000000" }}
                          unauthorized={() => {}}
                        />
                      }
                    />
                    <Route
                      path="/threads/:threadId"
                      element={
                        <GuestAccessContext value={guest}>
                          <ConversationPage
                            profile={{ display_name: "Test", color: "#000000" }}
                            unauthorized={() => {}}
                          />
                        </GuestAccessContext>
                      }
                    />
                    <Route path="*" element={<p>Other page</p>} />
                  </Routes>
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
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Build this"));
}

it.each([true])(
  "dictates locally with the Project only when the draft scope matches (override: %s)",
  async (override) => {
    dictationEnabled = true;
    vi.mocked(recordAudio).mockResolvedValue(async () => new Blob());
    const view = mount();
    await fill();
    if (override)
      act(() => {
        creations.current!.defaults.local_roots = ["/custom"];
        creations.current!.composer.notify();
      });
    fireEvent.change(view.container.querySelector('input[type="file"]')!, {
      target: {
        files: [new File(["notes"], "notes.txt", { type: "text/plain" })],
      },
    });
    await screen.findByRole("button", { name: "notes.txt - ready to upload" });
    const editor = EditorView.findFromDOM(
      view.container.querySelector(".cm-editor")!,
    )!;
    const start = editor.state.doc.toString().indexOf("this");
    expect(start).toBeGreaterThanOrEqual(0);
    act(() =>
      editor.dispatch({ selection: { anchor: start, head: start + 4 } }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Stop recording" }),
    );
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(new URL(writes[0].url).pathname).toBe("/api/dictation");
    const body = await writes[0].json();
    expect(body.project_id).toBe(override ? undefined : "project-one");
    expect(body.thread_id).toBeUndefined();
    expect(body.focus_names).toEqual(["notes.txt"]);
    await waitFor(() =>
      expect(values(drafts.get(id)!.doc).prompt.trim()).toBe(
        "Build Example names",
      ),
    );
    expect(editor.state.selection.main.from).toBe(
      start + "Example names".length,
    );
    expect(reads.some((path) => path.includes("/attachments/"))).toBe(false);
  },
);

it("moves a mounted New chat composer to its successor after archive handoff", async () => {
  mount();
  await fill();
  const old = creations.current!;
  old.created = true;
  act(() => {
    creations.detachArchived(old.threadId, drafts);
  });
  const next = creations.current!;
  expect(next.threadId).not.toBe(old.threadId);
  expect(drafts.has(old.threadId)).toBe(false);
  expect(drafts.get(next.threadId)).toBe(next.composer);
  const editor = await screen.findByRole("textbox", { name: "Message" });
  expect(editor.textContent).toContain(values(next.composer.doc).prompt);
});

it("keeps the blank composer and files local, then creates, uploads, synchronizes and sends exactly once", async () => {
  paused = new Promise<void>((resolve) => {
    releaseUpload = resolve;
  });
  const view = mount();
  await fill();
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {
    target: {
      files: [new File(["notes"], "notes.txt", { type: "text/plain" })],
    },
  });
  await screen.findByRole("button", { name: "notes.txt - ready to upload" });
  expect(writes).toHaveLength(0);
  // Workbench discovery may read activity, but blank input has no Thread yet.
  expect(
    reads.some(
      (item) =>
        item.startsWith("/api/threads/") && item !== "/api/threads/activity",
    ),
  ).toBe(false);
  expect(ThreadDraft.prototype.connect).not.toHaveBeenCalled();
  const send = screen.getByRole("button", { name: "Send" });
  fireEvent.click(send);
  fireEvent.click(send);
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(screen.getByLabelText("Location").textContent).toBe("/new");
  // The authored text echoes at once; its position stays local until the Thread
  // exists and the server admits the message.
  const echoes = [...view.container.querySelectorAll("[data-message-id]")];
  expect(echoes).toHaveLength(1);
  expect(echoes[0].textContent).toContain("Build this");
  expect(screen.getByRole("button", { name: "Submitting" })).toBeTruthy();
  await act(async () => releaseUpload!());
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(writes.map((request) => new URL(request.url).pathname)).toEqual([
    "/api/threads",
    `/api/threads/${id}/attachments`,
    `/api/threads/${id}/submit`,
  ]);
  expect(await writes[0].json()).toEqual({
    thread_id: id,
    defaults: { project_id: "project-one" },
  });
  const submitted: Schema<"SubmitRequest"> = await writes[2].json();
  expect(submitted).toMatchObject({
    draft: { draft_id: "draft-one" },
    mode: "normal",
    parts: [{ attachment_id: "attachment-one" }, "Build this"],
    source_id: expect.stringMatching(/^input_[0-9a-f]{32}$/),
  });
  const captured = replica(decode(submitted.draft!.update_base64));
  try {
    expect(values(captured)).toEqual({
      prompt: "Build this",
      attachment_ids: ["attachment-one"],
    });
  } finally {
    captured.destroy();
  }
  expect(values(drafts.get(id)!.doc).prompt).toBe("");
});

it("retains rejected creation input and permits an explicit retry with the same identity", async () => {
  failure = "reject";
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Configuration not ready");
  expect(values(drafts.get(id)!.doc).prompt).toBe("Build this");
  expect(creations.current!.attempted).toBe(false);
  failure = null;
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect((await writes[0].json()).thread_id).toBe(
    (await writes[1].json()).thread_id,
  );
});

it("keeps rejected first input on the New page and retries without recreating the Thread", async () => {
  failure = "submit-reject";
  const view = mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Chat busy");
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByText("Project changes are paused");
  expect(
    screen.getByRole("link", { name: "Open saved draft" }).getAttribute("href"),
  ).toBe(`/threads/${id}?compose=1`);
  expect(creations.current!.defaults.project_id).toBe("project-one");
  expect(screen.getByLabelText("Location").textContent).toBe("/new");
  expect(view.container.querySelector("[data-message-id]")).toBeNull();
  expect(values(drafts.get(id)!.doc).prompt).toBe("Build this");
  expect(writes).toHaveLength(2);
  failure = null;
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(writes.map((request) => new URL(request.url).pathname)).toEqual([
    "/api/threads",
    `/api/threads/${id}/submit`,
    `/api/threads/${id}/submit`,
  ]);
  expect(values(drafts.get(id)!.doc).prompt).toBe("");
});

it("does not send after navigating away during creation and preserves the draft for return", async () => {
  let resume!: () => void;
  paused = new Promise<void>((resolve) => {
    resume = resolve;
  });
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  await act(async () => resume());
  expect(writes).toHaveLength(1);
  expect(screen.getByLabelText("Location").textContent).toBe("/settings");
  fireEvent.click(screen.getByRole("link", { name: "Return to draft" }));
  await screen.findByRole("textbox", { name: "Shared prompt" });
  expect(values(drafts.get(id)!.doc).prompt).toBe("Build this");
  expect(writes).toHaveLength(1);
});

it("does not steal navigation when an uncertain creation is reconciled after leaving the page", async () => {
  failure = "create";
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(
    "Unable to reach the server. Check your connection and try again.",
  );
  let resume!: () => void;
  readPaused = new Promise<void>((resolve) => {
    resume = resolve;
  });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(reads).toContain(`/api/threads/${id}`));
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  await act(async () => resume());
  expect(creations.current!.created).toBe(true);
  expect(screen.getByLabelText("Location").textContent).toBe("/settings");
  expect(writes).toHaveLength(1);
});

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
  await user.click(screen.getByRole("link", { name: "Settings" }));
  await user.click(screen.getByRole("link", { name: "Return to draft" }));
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
  expect(await writes[0].json()).toEqual({
    thread_id: id,
    defaults: {
      project_id: "project-one",
      agent_id: "agent-two",
      default_model_id: "model-one",
      model_controls: { thinking: "low" },
    },
  });
  expect(await writes[1].json()).toEqual({
    draft: capture.mock.results.at(-1)!.value.snapshot,
    mode: "normal",
    parts: ["Build this"],
    source_id: expect.stringMatching(/^input_[0-9a-f]{32}$/),
  });
});

it("persists model and effort across a fresh composer without submit overrides", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const view = mount(`/threads/${id}`);
  const settings = () =>
    screen.findByRole("button", { name: "Agent & Model settings" });
  await user.click(await settings());
  await user.click(screen.getByRole("button", { name: "Model" }));
  await user.click(
    await screen.findByRole("button", { name: "Primary model" }),
  );
  await user.click(screen.getByRole("button", { name: "Thinking" }));
  await user.click(screen.getByRole("button", { name: "Quick thinking" }));
  view.unmount();
  drafts = new Map();
  queries.clear();
  mount(`/threads/${id}`);
  await waitFor(async () =>
    expect((await settings()).textContent).toContain("Quick thinking"),
  );
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Continue"));
  const send = screen.getByRole("button", { name: "Send" });
  await waitFor(() => expect(send).toHaveProperty("disabled", false));
  await user.click(send);
  await waitFor(() => expect(writes).toHaveLength(3));
  expect(await writes[0].json()).toEqual({
    expected_version: 1,
    patch: { default_model_id: "model-one" },
  });
  expect(await writes[1].json()).toEqual({
    expected_version: 2,
    patch: { model_controls: { thinking: "low" } },
  });
  const submitted = await writes[2].json();
  expect(submitted).not.toHaveProperty("thinking");
  expect(submitted).not.toHaveProperty("model_id");
});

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
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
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
  await waitFor(() => expect(reads).toContain(`/api/threads/${id}/transcript`));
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

it("uses one composer across project plus actions, Home and settings without creating Threads", async () => {
  mount();
  await fill();
  const editor = screen.getByRole("textbox", { name: "Message" });
  const original = creations.current!;
  act(() => {
    original.defaults.default_model_id = "model-two";
    original.composer.notify();
  });
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(screen.getByRole("textbox", { name: "Message" })).toBe(editor);
  expect(editor.textContent).toBe("Build this");
  expect(creations.current).toBe(original);
  expect(original.defaults.project_id).toBe("project-two");
  expect(original.defaults.default_model_id).toBe("model-two");
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  fireEvent.click(screen.getByRole("link", { name: "Home" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(screen.getByRole("textbox", { name: "Message" }).textContent).toBe(
    "Build this",
  );
  fireEvent.click(screen.getByRole("link", { name: "New without project" }));
  await screen.findByRole("heading", { name: "What can I help with?" });
  expect(creations.current!.defaults.project_id).toBeNull();
  expect(values(original.composer.doc).prompt).toBe("Build this");
  expect(writes).toHaveLength(0);
  expect(screen.getByLabelText("Location").textContent).toBe("/new");
});

it.each(["project-two"])(
  "adopts the explicit Project while keeping an editable saved draft (previous Project: %s)",
  async (projectId) => {
    const draft = creations.current!;
    draft.defaults = { project_id: projectId };
    if (projectId) draft.coordinatorThreadId = ownerId;
    draft.composer.doc.getText("text").insert(0, "Keep my draft");
    draft.save();

    reload(path);
    await waitFor(() =>
      expect(
        screen.getByRole("combobox", { name: "Project" }).textContent,
      ).toBe("Example project"),
    );
    expect(screen.getByRole("textbox", { name: "Message" }).textContent).toBe(
      "Keep my draft",
    );
    expect(creations.current?.threadId).toBe(id);
    expect(creations.current?.coordinatorThreadId).toBeUndefined();
    expect(writes).toHaveLength(0);
  },
);

it("explains a frozen project from sidebar plus and unlocks it only after a missing-identity check", async () => {
  failure = "create";
  mount(path, true);
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(
    "Unable to reach the server. Check your connection and try again.",
  );
  const original = creations.current!;
  fireEvent.click(
    screen.getByRole("button", { name: "New chat in Second project" }),
  );
  await screen.findByText("Project changes are paused");
  expect(screen.getByLabelText("Search").textContent).toBe(
    "?project=project-one",
  );
  expect(original.defaults.project_id).toBe("project-one");

  // A failed observation must retain the lock and input, not imply absence.
  readFailure = true;
  fireEvent.click(screen.getByRole("button", { name: "Check chat status" }));
  await screen.findByText("Thread detail unavailable");
  expect(original.attempted).toBe(true);
  expect(writes).toHaveLength(1);

  readFailure = false;
  readMissing = true;
  let resume!: () => void;
  readPaused = new Promise<void>((resolve) => {
    resume = resolve;
  });
  fireEvent.click(screen.getByRole("button", { name: "Check chat status" }));
  await screen.findByRole("button", { name: "Checking chat…" });
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  fireEvent.click(
    screen.getByRole("button", { name: "New chat in Second project" }),
  );
  expect(original.defaults.project_id).toBe("project-one");
  await act(async () => resume());
  await screen.findByText(
    "No chat found. You can change projects now. Your input is saved here.",
  );
  expect(original.attempted).toBe(false);
  expect(
    JSON.parse(localStorage.getItem("a13n-harness-ui.new-draft")!).attempted,
  ).toBe(false);
  fireEvent.click(
    screen.getByRole("button", { name: "New chat in Second project" }),
  );
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(creations.current).toBe(original);
  expect(original.defaults.project_id).toBe("project-two");
  expect(values(original.composer.doc).prompt).toBe("Build this");
  expect(writes).toHaveLength(1);
});

it("checks uncertain creation without input and opens the exact existing chat without sending", async () => {
  failure = "create";
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(
    "Unable to reach the server. Check your connection and try again.",
  );
  act(() => {
    const text = creations.current!.composer.doc.getText("text");
    text.delete(0, text.length);
  });
  reload(newConversationPath("project-two"));
  fireEvent.click(
    await screen.findByRole("button", { name: "Check chat status" }),
  );
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(reads).toContain(`/api/threads/${id}`);
  expect(creations.current!.created).toBe(true);
  expect(writes).toHaveLength(1);
});

it.each([true])(
  "cancels the old status check before returning to New (missing: %s)",
  async (missing) => {
    failure = "create";
    mount();
    await fill();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText(
      "Unable to reach the server. Check your connection and try again.",
    );
    let resume!: () => void;
    readPaused = new Promise<void>((resolve) => {
      resume = resolve;
    });
    fireEvent.click(
      await screen.findByRole("button", { name: "Check chat status" }),
    );
    await waitFor(() => expect(reads).toContain(`/api/threads/${id}`));
    fireEvent.click(screen.getByRole("link", { name: "Settings" }));
    fireEvent.click(screen.getByRole("link", { name: "Return to draft" }));
    await screen.findByRole("button", { name: "Check chat status" });
    readMissing = missing;
    await act(async () => resume());
    expect(creations.current!.created).toBe(false);
    expect(creations.current!.attempted).toBe(true);
    expect(screen.getByLabelText("Location").textContent).toBe("/new");
    expect(writes).toHaveLength(1);
  },
);

it("waits for creation already in flight before checking status after navigation", async () => {
  let resume!: () => void;
  paused = new Promise<void>((resolve) => {
    resume = resolve;
  });
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  fireEvent.click(screen.getByRole("link", { name: "Return to draft" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Check chat status" }),
  );
  await screen.findByRole("button", { name: "Checking chat…" });
  expect(reads).not.toContain(`/api/threads/${id}`);
  expect(
    (screen.getByRole("button", { name: "Submitting" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  await act(async () => resume());
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(writes).toHaveLength(1);
});

it("unlocks creation choices on the backend missing-thread response when retrying Send", async () => {
  failure = "create";
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(
    "Unable to reach the server. Check your connection and try again.",
  );
  readMissing = true;
  fireEvent.click(await screen.findByRole("button", { name: "Send" }));
  await screen.findByText(
    "Chat not found. Your input is saved here. Send again to retry creating the same chat.",
  );
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(creations.current!.attempted).toBe(false);
  expect(creations.current!.threadId).toBe(id);
  expect(writes).toHaveLength(1);
});

it("restores text and choices after a full reload and persists deleting the input", async () => {
  mount();
  await fill();
  act(() => {
    creations.current!.defaults.default_model_id = "model-two";
    creations.current!.composer.notify();
  });
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  reload("/");
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(screen.getByRole("textbox", { name: "Message" }).textContent).toBe(
    "Build this",
  );
  expect(creations.current!.threadId).toBe(id);
  expect(screen.getByLabelText(/^Agent: .*\. Model:/).textContent).toContain(
    "Other model",
  );
  act(() => {
    const text = creations.current!.composer.doc.getText("text");
    text.delete(0, text.length);
  });
  reload("/");
  await screen.findByRole("textbox", { name: "Message" });
  expect(values(creations.current!.composer.doc).prompt).toBe("");
  expect(writes).toHaveLength(0);
});

it("creates the selected project only on Send, then starts a fresh singleton after acceptance", async () => {
  mount();
  await fill();
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect((await writes[0].json()).defaults.project_id).toBe("project-two");
  expect(localStorage.getItem("a13n-harness-ui.new-draft")).toBeNull();
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("textbox", { name: "Message" });
  expect(values(creations.current!.composer.doc).prompt).toBe("");
  expect(creations.current!.threadId).not.toBe(id);
  expect(writes).toHaveLength(2);
});

it("retains the exact identity and frozen project when creation is uncertain across reload", async () => {
  failure = "create";
  mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(
    "Unable to reach the server. Check your connection and try again.",
  );
  reload(newConversationPath("project-two"));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(creations.current!.attempted).toBe(true);
  expect(creations.current!.threadId).toBe(id);
  expect(creations.current!.defaults.project_id).toBe("project-one");
  expect(screen.getByRole("textbox", { name: "Message" }).textContent).toBe(
    "Build this",
  );
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(reads).toContain(`/api/threads/${id}`);
  expect(writes).toHaveLength(1);
  expect(values(drafts.get(id)!.doc).prompt).toBe("Build this");
});

it("keeps an uncertain submission blocked after reload rather than replaying input", async () => {
  failure = "submit";
  const view = mount();
  await fill();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(drafts.get(id)!.submission.kind).toBe("unknown"));
  expect(screen.getByLabelText("Location").textContent).toBe("/new");
  expect(view.container.querySelector("[data-message-id]")).toBeNull();
  expect(
    screen.queryByRole("button", { name: "Allow new message" }),
  ).toBeNull();
  expect(values(drafts.get(id)!.doc).prompt).toBe("Build this");
  expect(writes).toHaveLength(2);
  reload();
  await screen.findByText(/Your message may already be sent\. Open the chat/);
  expect(creations.current!.composer.submission.kind).toBe("unknown");
  const restored = creations.current!.composer;
  const textbox = screen.getByRole("textbox", { name: "Shared prompt" });
  const originalReads = reads.length;
  const originalWrites = writes.length;
  await act(() => i18n.changeLanguage("zh-CN"));
  await screen.findByText("你的消息可能已发送。再次发送前，请打开对话确认。");
  expect(screen.getByRole("textbox", { name: "共享输入" })).toBe(textbox);
  expect(textbox.textContent).toBe("Build this");
  expect(creations.current!.composer).toBe(restored);
  expect(restored.submission.kind).toBe("unknown");
  expect(screen.getByRole("button", { name: "发送" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(reads).toHaveLength(originalReads);
  expect(writes).toHaveLength(originalWrites);
  await act(() => i18n.changeLanguage("en"));
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByText("Project changes are paused");
  expect(creations.current!.defaults.project_id).toBe("project-one");
  expect(
    screen.queryByRole("button", { name: "Check chat status" }),
  ).toBeNull();
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  expect(
    screen.getByRole("textbox", { name: "Shared prompt" }).textContent,
  ).toBe("Build this");
  expect(writes).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "Review message" }));
  await screen.findByRole("button", { name: "Refresh chat" });
  expect(screen.getByLabelText("Location").textContent).toBe(`/threads/${id}`);
  expect(reads).toContain(`/api/threads/${id}/transcript`);
  expect(drafts.get(id)!.submission.kind).toBe("unknown");
  expect(writes).toHaveLength(2);
});

it("translates browser draft persistence errors without losing input or retrying writes", async () => {
  mount();
  await fill();
  const composer = creations.current!.composer;
  const textbox = screen.getByRole("textbox", { name: "Message" });
  const save = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("Storage full");
  });
  act(() => composer.doc.getText("text").insert(0, "Keep "));
  await screen.findByText(
    "Couldn't save the draft. Keep this tab open to keep your input.",
  );
  const attempts = save.mock.calls.length;
  const originalReads = reads.length;
  await act(() => i18n.changeLanguage("zh-CN"));
  await screen.findByText("无法保存草稿。请保持此标签页打开，以保留输入。");
  expect(screen.getByRole("textbox", { name: "消息" })).toBe(textbox);
  expect(textbox.textContent).toBe("Keep Build this");
  expect(save).toHaveBeenCalledTimes(attempts);
  expect(reads).toHaveLength(originalReads);
  expect(writes).toHaveLength(0);
  save.mockRestore();
  act(() => composer.doc.getText("text").insert(0, "Saved "));
  await waitFor(() =>
    expect(
      screen.queryByText("无法保存草稿。请保持此标签页打开，以保留输入。"),
    ).toBeNull(),
  );
  expect(values(composer.doc).prompt).toBe("Saved Keep Build this");
});

it("retains staged files across project switches and explicitly requires reattachment after reload", async () => {
  const view = mount();
  await fill();
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {
    target: {
      files: [new File(["notes"], "notes.txt", { type: "text/plain" })],
    },
  });
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(creations.current!.composer.uploads.size).toBe(1);
  reload("/");
  await screen.findByText(/Local attachments are lost on reload/);
  expect(values(creations.current!.composer.doc).prompt).toBe("Build this");
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  expect(writes).toHaveLength(0);
});

it("retains accepted input on a saved-page read failure and starts a fresh draft on plus", async () => {
  readFailure = true;
  focusUnavailable = true;
  mount();
  await fill();
  const send = screen.getByRole<HTMLButtonElement>("button", { name: "Send" });
  await waitFor(() => expect(send.disabled).toBe(false));
  fireEvent.click(send);
  await waitFor(() =>
    expect(queries.getQueryState(["thread", id, "detail"])?.status).toBe(
      "error",
    ),
  );
  await screen.findByText("Thread detail unavailable");
  expect(screen.getByLabelText("Location").textContent).toBe(`/threads/${id}`);
  expect(drafts.get(id)!.localInputs[0].state).toBe("accepted");
  expect(screen.queryByText("Not sent - input retained")).toBeNull();
  expect(creations.current).toBeUndefined();
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await screen.findByRole("heading", {
    name: "What can I help with?",
  });
  expect(creations.current!.threadId).not.toBe(id);
  expect(creations.current!.attempted).toBe(false);
  expect(writes).toHaveLength(2);
});

it("preserves native deep-link parameters when restoring or changing Project", async () => {
  const user = (await import("@testing-library/user-event")).default.setup();
  mount("/?native=files&native_path=%2Ftmp%2Fnotes.txt&terminal=terminal-one");
  await screen.findByRole("textbox", { name: "Message" });
  await waitFor(() =>
    expect(screen.getByLabelText("Search").textContent).toContain("project="),
  );
  await user.click(screen.getByRole("combobox", { name: "Project" }));
  await user.click(
    await screen.findByRole("option", { name: "Second project" }),
  );
  await waitFor(() =>
    expect(creations.current!.defaults.project_id).toBe("project-two"),
  );
  const search = new URLSearchParams(
    screen.getByLabelText("Search").textContent!,
  );
  expect(search.get("native")).toBe("files");
  expect(search.get("native_path")).toBe("/tmp/notes.txt");
  expect(search.get("terminal")).toBe("terminal-one");
  expect(search.get("project")).toBe("project-two");
});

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
      ).pathname.endsWith("/transcript")
    )
      return json({
        continuation_id: "initial:one",
        entries: [
          {
            position: 0,
            message_kind: "response",
            parts: [{ kind: "assistant", text: "Saved response" }],
          },
        ],
        next_cursor: null,
      });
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
                  message_kind: "response",
                  parts: [{ kind: "assistant", text: `Updated ${next}` }],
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

it("waits for project, catalog and the selected defaults before exposing the new composer", async () => {
  const release = new Map<string, () => void>();
  const waits = new Map(
    [
      "/api/projects",
      "/api/selectors",
      "/api/threads/configuration-preview",
    ].map((path) => [
      path,
      new Promise<void>((resolve) => release.set(path, resolve)),
    ]),
  );
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const path = new URL((request as Request).url).pathname;
    await waits.get(path);
    return original(request);
  });
  mount();
  expect(screen.getByText("Preparing your chat…")).toBeTruthy();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("heading")).toBeNull();
  await act(async () => release.get("/api/projects")!());
  await act(async () => release.get("/api/selectors")!());
  expect(screen.queryByRole("textbox")).toBeNull();
  await act(async () => release.get("/api/threads/configuration-preview")!());
  const editor = await screen.findByRole("textbox", { name: "Message" });
  expect(document.activeElement).toBe(editor);
  expect(
    screen.getByRole("combobox", { name: "Project" }).textContent,
  ).toContain("Example project");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("button", { name: "Chat options" }));
  await user.click(screen.getByRole("button", { name: "Environments" }));
  expect(
    screen.getByRole("combobox", { name: "Local mode" }).textContent,
  ).toContain("Use default");
  expect(
    screen.getByText(/Runs as the server account without a sandbox/),
  ).toBeTruthy();
  expect(screen.queryByText("Preparing your chat…")).toBeNull();
  expect(writes).toHaveLength(0);
});

it("keeps the new draft sendable during background preview refresh and explains changed defaults", async () => {
  mount();
  await fill();
  const editor = screen.getByRole("textbox", { name: "Message" });
  let release!: () => void;
  const paused = new Promise<void>((resolve) => {
    release = resolve;
  });
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    if (
      new URL((request as Request).url).pathname.endsWith(
        "configuration-preview",
      )
    )
      await paused;
    return original(request);
  });
  act(() => {
    void queries.invalidateQueries({ queryKey: ["new-thread-preview"] });
  });
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(false);
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  const send = screen.getByRole<HTMLButtonElement>("button", { name: "Send" });
  await waitFor(() => expect(send.title).toBe("Updating chat settings…"));
  expect(send.disabled).toBe(true);
  expect(screen.queryByText("Updating chat settings…")).toBeNull();
  expect(screen.getByRole("textbox", { name: "Message" })).toBe(editor);
  expect(screen.queryByText("Preparing your chat…")).toBeNull();
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(writes).toHaveLength(0);
  await act(async () => release());
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  fireEvent.keyDown(editor, { key: "Enter" });
  await waitFor(() => expect(writes).toHaveLength(2));
  expect((await writes[0].json()).defaults.project_id).toBe("project-two");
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
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Keep this"));
  fireEvent.keyDown(editor, { key: "Enter" });
  expect(writes).toHaveLength(0);
  expect(values(drafts.get(id)!.doc).prompt).toBe("Keep this");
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
            message_kind: "response",
            parts: [{ kind: "assistant", text: "Cached body" }],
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

it("shows saved content with a reconnect notice when the initial live connection fails", async () => {
  focusUnavailable = true;
  vi.useFakeTimers();
  try {
    await act(async () => {
      mount(`/threads/${id}`);
    });
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByRole("textbox", { name: "Shared prompt" })).toBeTruthy();
    expect(screen.getByText(/Reconnecting live updates/)).toBeTruthy();
    expect(screen.queryByText("Opening chat…")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it.each([true])(
  "restores reading position before automatic pagination after delayed opening (saved: %s)",
  async (saved) => {
    if (saved)
      localStorage.setItem(
        `a13n-harness-ui.scroll.${id}`,
        JSON.stringify({ top: 430, follow: false }),
      );
    let releaseFocus!: () => void;
    let releaseHistory!: () => void;
    focusPaused = new Promise<void>((resolve) => {
      releaseFocus = resolve;
    });
    const delayedHistory = new Promise<void>((resolve) => {
      releaseHistory = resolve;
    });
    const historyRequests: string[] = [];
    const original = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (request) => {
      const url = new URL((request as Request).url);
      if (!url.pathname.endsWith("/transcript")) return original(request);
      historyRequests.push(url.search);
      await delayedHistory;
      return json({
        continuation_id: "initial:one",
        entries: [],
        next_cursor: "older",
      });
    });
    const view = mount(`/threads/${id}`);
    const reader = view.container.querySelector(
      '[class*="reading"]',
    )! as HTMLElement;
    let top = 0;
    Object.defineProperties(reader, {
      scrollHeight: { get: () => 2500 },
      clientHeight: { get: () => 500 },
      scrollTop: {
        get: () => top,
        set: (value: number) => {
          top = Math.max(0, Math.min(2000, value));
        },
      },
    });
    await waitFor(() => expect(historyRequests).toHaveLength(1));
    await act(async () => releaseHistory());
    await waitFor(() =>
      expect(
        queries.getQueryData(["thread", id, "history", null]),
      ).toBeTruthy(),
    );
    fireEvent.scroll(reader);
    expect(historyRequests).toHaveLength(1);
    expect(top).toBe(saved ? 430 : 2000);
    expect(screen.queryByText("Opening chat…")).toBeNull();
    await act(async () => releaseFocus());
    await screen.findByRole("textbox", { name: "Shared prompt" });
    expect(top).toBe(saved ? 430 : 2000);
    expect(historyRequests).toHaveLength(1);
  },
);

it("loads previous turns independently of complete turn loading, including a retry", async () => {
  const requests: string[] = [];
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/transcript")) return original(request);
    const cursor = url.searchParams.get("cursor") ?? "latest";
    if (url.searchParams.has("turn_id"))
      return json({
        continuation_id: "initial:one",
        entries: Array.from({ length: 97 }, (_, index) => ({
          position: index + 4,
          message_kind: index === 0 ? "request" : "response",
          parts:
            index === 0
              ? [{ kind: "user", text: "Current task" }]
              : index === 96
                ? [{ kind: "assistant", text: "Current answer" }]
                : index === 1
                  ? [{ kind: "thinking", text: "Folded intermediate work" }]
                  : [],
        })),
        next_cursor: "previous-turn",
      });
    requests.push(cursor);
    if (requests.filter((item) => item === "previous-turn").length === 1)
      return json(
        { error: { message: "History temporarily unavailable" } },
        503,
      );
    const earlier = cursor === "previous-turn";
    return json({
      continuation_id: "initial:one",
      entries: [
        {
          position: earlier ? 3 : cursor === "steps" ? 70 : 100,
          message_kind: "response",
          parts: [
            {
              kind: cursor === "steps" ? "reasoning" : "assistant",
              text: earlier
                ? "Previous answer"
                : cursor === "steps"
                  ? "Folded intermediate work"
                  : "Current answer",
            },
          ],
        },
      ],
      boundary_entries: [
        {
          position: earlier ? 2 : 4,
          message_kind: "request",
          parts: [
            {
              kind: "user",
              text: earlier ? "Previous task" : "Current task",
            },
          ],
        },
      ],
      turns: [
        {
          turn_id: earlier ? "previous" : "current",
          input_position: earlier ? 2 : 4,
          end_position: earlier ? 4 : 101,
          final_position: earlier ? 3 : 100,
          preview: earlier ? "Previous task" : "Current task",
          tool_count: earlier ? 0 : 50,
          steering_count: 0,
        },
      ],
      next_cursor: earlier ? "oldest" : "steps",
      earlier_turns_cursor: earlier ? "oldest" : "previous-turn",
      later_turns_cursor: null,
    });
  });
  const view = mount(`/threads/${id}`, false, false, null, true);
  const reader = view.container.querySelector(
    '[class*="reading"]',
  )! as HTMLElement;
  let top = 0;
  const height = () =>
    1400 + (reader.textContent?.includes("Previous answer") ? 900 : 0);
  Object.defineProperties(reader, {
    clientHeight: { get: () => 600 },
    scrollHeight: { get: height },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = Math.max(0, Math.min(height() - 600, value));
      },
    },
  });
  await screen.findByText("Current answer");
  expect(requests).toEqual(["latest"]);
  fireEvent.wheel(reader, { deltaY: -100 });
  reader.scrollTop = 40;
  fireEvent.scroll(reader);
  await screen.findByText("Previous answer");
  const expectedRequests = ["latest", "previous-turn", "previous-turn"];
  expect(requests).toEqual(expectedRequests);
  expect(top).toBe(940);
  expect(
    screen.queryByRole("button", {
      name: "Load earlier messages in this turn",
    }),
  ).toBeNull();
  const details = await screen.findByRole("button", {
    name: /Work log/,
  });
  expect(details.getAttribute("aria-expanded")).toBe("false");
  expect(screen.queryByText("Folded intermediate work")).toBeNull();
  fireEvent.click(details);
  const work = screen.getByText("Folded intermediate work");
  expect(work.closest("[hidden]")).toBeNull();
  fireEvent.click(details);
  expect(screen.getByText("Folded intermediate work")).toBe(work);
  expect(work.closest("[hidden]")).toBeTruthy();
  fireEvent.scroll(reader);
  await act(async () => {});
  expect(requests).toEqual(expectedRequests);
});

it("automatically loads the whole visible turn when away from the top", async () => {
  const requests: string[] = [];
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/transcript")) return original(request);
    requests.push(url.search);
    return json({
      continuation_id: "initial:one",
      entries: [
        ...(url.searchParams.has("cursor")
          ? Array.from({ length: 100 }, (_, position) => ({
              position,
              message_kind: "request",
              parts:
                position === 0 ? [{ kind: "user", text: "Long task" }] : [],
            }))
          : []),
        {
          position: 100,
          message_kind: "response",
          parts: [{ kind: "assistant", text: "Short final" }],
        },
      ],
      boundary_entries: [
        {
          position: 0,
          message_kind: "request",
          parts: [{ kind: "user", text: "Long task" }],
        },
      ],
      turns: [
        {
          turn_id: "long",
          input_position: 0,
          end_position: 101,
          final_position: 100,
          preview: "Long task",
          tool_count: 50,
          steering_count: 0,
        },
      ],
      next_cursor: url.searchParams.has("cursor") ? null : "older",
    });
  });
  const view = mount(`/threads/${id}`);
  const reader = view.container.querySelector(
    '[class*="reading"]',
  )! as HTMLElement;
  Object.defineProperties(reader, {
    clientHeight: { get: () => 600 },
    scrollHeight: { get: () => 1400 },
    scrollTop: { get: () => 800, set: () => {} },
  });
  await screen.findByText("Short final");
  await waitFor(() => expect(requests).toHaveLength(3));
  await waitFor(() => expect(screen.queryByText("Loading turn…")).toBeNull());
  fireEvent.scroll(reader);
  await act(async () => {});
  expect(requests).toHaveLength(3);
  expect(requests[1]).toContain("turn_id=long");
  expect(requests[2]).toContain("turn_id=long");
  expect(requests[2]).toContain("cursor=older");
  expect(
    screen.queryByRole("button", {
      name: "Load earlier messages in this turn",
    }),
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
    if (url.pathname === `/api/threads/${id}/inputs`)
      return json({
        continuation_id: "initial:one",
        turns: [turn(true), turn(false)],
      });
    if (!url.pathname.endsWith("/transcript")) return original(request);
    const old = url.searchParams.get("turn_id") === "old";
    return json({
      continuation_id: "initial:one",
      entries: [
        {
          position: old ? 0 : 10,
          message_kind: "request",
          parts: [{ kind: "user", text: old ? "Earlier task" : "Latest task" }],
        },
        {
          position: old ? 1 : 11,
          message_kind: "response",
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
    });
  });
}

it("returns to the latest window when New output is clicked from a historical input", async () => {
  mockConversationWindows();
  mount(`/threads/${id}`);
  await screen.findByText("Latest answer");
  fireEvent.click(
    await screen.findByRole("button", { name: "Input 1: Earlier task" }),
  );
  await screen.findByText("Earlier answer");
  expect(screen.queryByText("Latest answer")).toBeNull();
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
                message_kind: "response",
                parts: [
                  { kind: "assistant", text: "Additional checkpoint output" },
                ],
              },
            ],
          })),
        },
    );
  });
  fireEvent.click(await screen.findByRole("button", { name: "New output" }));
  await screen.findByText("Latest answer");
  expect(screen.queryByText("Earlier answer")).toBeNull();
  expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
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

it.each(["before"])(
  "offers a jump when scrolling away %s an ACP question arrives, but not at the latest bottom",
  async (timing) => {
    const { reader, bottom, updateAcp } = mountResponseConversation();
    await screen.findByText("Latest answer");
    await screen.findByText("Working…");
    expect(reader.scrollTop).toBe(bottom);
    if (timing === "before") {
      scrollUpFromLatest(reader);
      expect(responseButton()).toBeNull();
    }
    await updateAcp("pending");
    await screen.findByText(acpQuestionText);
    expect(screen.queryByText("Working…")).toBeNull();
    if (timing === "after") {
      expect(reader.scrollTop).toBe(bottom);
      expect(responseButton()).toBeNull();
      // Interacting with the card pauses following, but is not a scroll up.
      fireEvent.pointerDown(screen.getByText(acpQuestionText));
      expect(responseButton()).toBeNull();
      scrollUpFromLatest(reader);
    }
    expect(reader.scrollTop).toBeLessThan(bottom);
    expect(responseButton()).toBeTruthy();

    reader.scrollTop = bottom;
    fireEvent.scroll(reader);
    expect(responseButton()).toBeNull();

    scrollUpFromLatest(reader);
    fireEvent.click(responseButton()!);
    expect(reader.scrollTop).toBe(bottom);
    expect(responseButton()).toBeNull();
    expect(screen.getByText(acpQuestionText)).toBeTruthy();
    expect(writes).toHaveLength(0);
  },
);

it.each(["both"])(
  "returns from earlier history to the latest cards for %s input",
  async (kind) => {
    const acp = kind !== "native";
    const native = kind !== "ACP";
    const { reader, bottom } = mountResponseConversation({ acp, native });
    await screen.findByText("Latest answer");
    if (acp) await screen.findByText(acpQuestionText);
    if (native) await screen.findByText(nativeQuestionText);
    expect(screen.queryByText("Working…")).toBeNull();
    expect(responseButton()).toBeNull();
    fireEvent.click(
      await screen.findByRole("button", { name: "Input 1: Earlier task" }),
    );
    await screen.findByText("Earlier answer");
    expect(screen.queryByText("Latest answer")).toBeNull();
    expect(screen.queryByText(acpQuestionText)).toBeNull();
    expect(screen.queryByText(nativeQuestionText)).toBeNull();
    expect(screen.queryByRole("button", { name: "New output" })).toBeNull();

    fireEvent.click(responseButton()!);
    await screen.findByText("Latest answer");
    if (acp) expect(screen.getByText(acpQuestionText)).toBeTruthy();
    if (native) expect(screen.getByText(nativeQuestionText)).toBeTruthy();
    expect(screen.queryByText("Earlier answer")).toBeNull();
    expect(screen.queryByRole("button", { name: "Back to latest" })).toBeNull();
    expect(responseButton()).toBeNull();
    expect(reader.scrollTop).toBe(bottom);
    expect(writes).toHaveLength(0);
  },
);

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
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
      true,
    ),
  );
  const submit = writes.find((request) => request.url.endsWith("/submit"))!;
  const submitted = await submit.json();
  expect(submitted.mode).toBe("worktree");
  expect(submitted).not.toHaveProperty("environment");
  expect(await writes[0].json()).toHaveProperty(
    "defaults.environment_profile_id",
    "environment-native",
  );
  await waitFor(() => expect(drafts.get(id)!.mode).toBe("normal"));
});

it.each([false, true])(
  "repairs a failed creation preview and omits followed directories and the reset profile (worker=%s)",
  async (worker) => {
    const initial = creations.current!;
    initial.defaults = {
      project_id: "project-one",
      local_roots: ["/reviewed"],
      environment_bindings: [],
      default_environment: "workspace",
      environment_profile_id: "environment-removed",
    };
    if (worker) initial.coordinatorThreadId = ownerId;
    initial.save();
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
    mount(worker ? newConversationPath("project-one", ownerId) : path);
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await screen.findByRole("textbox", { name: "Message" });
    act(() => drafts.get(id)!.doc.getText("text").insert(0, "Keep my draft"));
    const send = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    expect(send.disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Chat options" }));
    await user.click(screen.getByRole("button", { name: "Environments" }));
    await screen.findByText("Applies when this chat is created.");
    await user.click(
      screen.getByRole("button", {
        name: worker ? "Follow Coordinator" : "Follow Project",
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
    const { defaults, coordinator_thread_id } = await writes[0].json();
    expect(coordinator_thread_id).toBe(worker ? ownerId : undefined);
    expect(defaults.project_id).toBe("project-one");
    for (const field of [
      "local_roots",
      "environment_bindings",
      "default_environment",
      "environment_profile_id",
    ])
      expect(defaults).not.toHaveProperty(field);
  },
);

it.each([false, true])(
  "preserves inherited project directories after applying projectless settings (profile edited=%s)",
  async (changeProfile) => {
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
          },
        ]);
      }
      if (pathname.endsWith("configuration-preview")) {
        const defaults = await request.clone().json();
        if (defaults.project_id === "project-one") {
          const response = await original(request);
          const result = await response.json();
          return json({
            configuration: {
              ...result.configuration,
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
    expect(screen.getByRole("button", { name: "Add folder" })).toBeTruthy();
    if (changeProfile) {
      await user.click(screen.getByRole("combobox", { name: "Local mode" }));
      await user.click(screen.getByRole("option", { name: /Sandbox/ }));
    }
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
    await user.click(send);
    await waitFor(() =>
      expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
        true,
      ),
    );
    expect((await writes[0].json()).defaults).toEqual({
      project_id: "project-one",
      ...(changeProfile
        ? { environment_profile_id: "environment-sandbox" }
        : {}),
    });
  },
);

it.each(["project", "custom"] as const)(
  "only uses inherited directories from a Project preview when the Project list fails (preview mode: %s)",
  async (mode) => {
    const custom = mode === "custom";
    if (custom) {
      const draft = creations.current!;
      draft.defaults = {
        project_id: "project-one",
        local_roots: ["/previous-draft"],
        environment_bindings: [],
        default_environment: null,
      };
      draft.save();
    }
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
            working_directory_mode: mode,
            local_roots: custom ? ["/previous-draft"] : ["/project-root"],
            environment_bindings: custom ? [] : bindings,
            default_environment: custom ? null : "build",
          },
        });
      }
      return original(request);
    });

    mount();
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await user.click(
      await screen.findByRole("button", { name: "Chat options" }),
    );
    await user.click(screen.getByRole("button", { name: "Environments" }));
    const dialog = within(screen.getByRole("dialog", { name: "Environments" }));
    const apply = dialog.getByRole<HTMLButtonElement>("button", {
      name: "Apply",
    });
    expect(queries.getQueryState(["projects"])?.status).toBe("error");
    expect(queries.getQueryData(["projects"])).toBeUndefined();

    if (custom) {
      expect(dialog.getByText("/previous-draft")).toBeTruthy();
      await user.click(dialog.getByRole("button", { name: "Follow Project" }));
      expect(dialog.getByText("Working directories unavailable")).toBeTruthy();
      expect(dialog.queryByText("/previous-draft")).toBeNull();
      expect(apply.disabled).toBe(true);
    } else {
      expect(
        dialog.getByRole("button", { name: "Follow Project", pressed: true }),
      ).toBeTruthy();
      expect(dialog.getByText("/project-root")).toBeTruthy();
      expect(dialog.queryByText("Working directories unavailable")).toBeNull();
    }

    await user.click(dialog.getByRole("button", { name: "Add folder" }));
    await user.type(
      dialog.getByRole("textbox", {
        name: custom ? "Server directory" : "Additional server directory 1",
      }),
      "/added{Enter}",
    );
    expect(
      dialog.getByRole("button", { name: "Custom", pressed: true }),
    ).toBeTruthy();
    expect(dialog.queryByText("Working directories unavailable")).toBeNull();
    await user.click(apply);
    expect(creations.current!.defaults).toEqual({
      project_id: "project-one",
      local_roots: custom ? ["/added"] : ["/project-root", "/added"],
      environment_bindings: custom ? [] : bindings,
      default_environment: custom ? null : "build",
    });
  },
);

it("sets the local profile in creation defaults without overriding the first Run", async () => {
  mount();
  await fill();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("button", { name: "Chat options" }));
  const trigger = await screen.findByRole("button", {
    name: "Environments",
  });
  await waitFor(() => expect(trigger.hasAttribute("disabled")).toBe(false));
  await user.click(trigger);
  await user.click(screen.getByRole("combobox", { name: "Local mode" }));
  await user.click(await screen.findByRole("option", { name: /Sandbox/ }));
  expect(creations.current!.defaults.environment_profile_id).toBeUndefined();
  expect(writes).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Environments" })).toBeNull(),
  );
  expect(creations.current!.defaults.environment_profile_id).toBe(
    "environment-sandbox",
  );
  expect(writes).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(writes.some((request) => request.url.endsWith("/submit"))).toBe(
      true,
    ),
  );
  const submit = writes.find((request) => request.url.endsWith("/submit"))!;
  expect(await submit.json()).not.toHaveProperty("environment");
  expect(writes.some((request) => request.method === "PATCH")).toBe(false);
  const { defaults } = await writes[0].json();
  expect(defaults.environment_profile_id).toBe("environment-sandbox");
  expect(defaults).not.toHaveProperty("local_roots");
});

it("reconciles steering, retries failed work-log reads and preserves mobile inspection scroll", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 700px)",
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const requests: string[] = [];
  // WebUI submissions carry canonical `input_` + 32 hex source IDs.
  const steeringId = `input_${"5".repeat(32)}`;
  const steeringParts = previewInput(steeringId, ["Please use plan B"]);
  let failSteps = true;
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/transcript")) return original(request);
    const cursor = url.searchParams.get("cursor");
    const execution = url.searchParams.get("turn_id") === "current";
    requests.push(
      execution
        ? `execution:${cursor ?? "latest"}`
        : `chat:${cursor ?? "latest"}`,
    );
    if (execution && cursor === "steps" && failSteps) {
      return json(
        {
          error: {
            code: "execution_read_failed",
            message: "Execution temporarily unavailable",
          },
        },
        503,
      );
    }
    const earlier = cursor === "previous-turn";
    return json({
      continuation_id: "initial:one",
      entries: earlier
        ? [
            {
              position: 0,
              message_kind: "request",
              parts: [{ kind: "user", text: "Previous prompt" }],
            },
            {
              position: 1,
              message_kind: "response",
              parts: [{ kind: "assistant", text: "Previous answer" }],
            },
          ]
        : execution && cursor === "steps"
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
              ...Array.from({ length: 75 }, (_, index) => ({
                position: index + 5,
                message_kind: "response",
                parts:
                  index === 0
                    ? [{ kind: "assistant", text: "Earlier progress text" }]
                    : [],
              })),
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
              ...Array.from({ length: 21 }, (_, index) => ({
                position: index + 81,
                message_kind: "request",
                parts: [],
              })),
            ],
      boundary_entries: earlier
        ? []
        : [
            {
              position: 2,
              message_kind: "request",
              parts: [{ kind: "user", text: "Current prompt" }],
            },
          ],
      turns: [
        {
          turn_id: earlier ? "previous" : "current",
          input_position: earlier ? 0 : 2,
          end_position: earlier ? 2 : 103,
          final_position: earlier ? 1 : 102,
          preview: earlier ? "Previous prompt" : "Current prompt",
        },
      ],
      next_cursor: earlier || cursor === "steps" ? null : "steps",
      earlier_turns_cursor: earlier ? null : "previous-turn",
      later_turns_cursor: null,
    });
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
        (reader.textContent?.includes("Previous answer") ? 900 : 0),
    },
    scrollTop: {
      get: () => top,
      set: (value: number) => {
        top = value;
      },
    },
  });
  await waitFor(() =>
    expect(
      queries.getQueryState([
        "thread",
        id,
        "turn-history",
        "initial:one",
        "current",
      ])?.status,
    ).toBe("error"),
  );
  const retry = await screen.findByRole("button", {
    name: "Retry loading turn",
  });
  expect(requests).toEqual([
    "chat:latest",
    "execution:latest",
    "execution:steps",
    "execution:latest",
    "execution:steps",
  ]);
  expect(
    screen.getByText("Current answer").closest("[data-execution-reader]"),
  ).toBeNull();
  // A failed complete-turn read cannot reveal a partial execution segment.
  expect(screen.queryByRole("button", { name: /Work log/ })).toBeNull();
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
  // The outer gesture loads the previous prompt, not the incomplete turn's cursor.
  fireEvent.wheel(reader, { deltaY: -100 });
  reader.scrollTop = 40;
  fireEvent.scroll(reader);
  await screen.findByText("Previous answer");
  expect(requests.at(-1)).toBe("chat:previous-turn");
  expect(screen.queryByText("Earlier execution work")).toBeNull();
  // A manual retry can complete the turn once the service recovers.
  failSteps = false;
  fireEvent.click(retry);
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
  expect(requests).toEqual([
    "chat:latest",
    "execution:latest",
    "execution:steps",
    "execution:latest",
    "execution:steps",
    "chat:previous-turn",
    "execution:latest",
    "execution:steps",
  ]);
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

it("keeps readable messages and an open execution reader through a multi-page checkpoint replacement", async () => {
  const input = {
    position: 0,
    message_kind: "request",
    parts: previewInput("round", ["Long task"]),
  };
  const progress = {
    position: 1,
    message_kind: "response",
    parts: [{ kind: "assistant", text: "Earlier progress" }],
  };
  const plan = {
    position: 2,
    message_kind: "response",
    parts: [{ kind: "thinking", text: "Inspect this plan" }],
  };
  const output = {
    position: 3,
    message_kind: "response",
    parts: [{ kind: "assistant", text: "Current progress" }],
  };
  const turn = {
    turn_id: "round",
    input_position: 0,
    end_position: 4,
    output_position: 3,
    preview: "Long task",
  };
  let finish!: () => void;
  const pausedTurn = new Promise<void>((resolve) => {
    finish = resolve;
  });
  let turnPages = 0;
  const original = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (request) => {
    const url = new URL((request as Request).url);
    if (!url.pathname.endsWith("/transcript")) return original(request);
    const replacement =
      url.searchParams.get("expected_continuation_id") === "C1";
    const fullTurn = url.searchParams.has("turn_id");
    if (fullTurn) {
      turnPages++;
      if (url.searchParams.has("cursor")) {
        await pausedTurn;
        return json({ entries: [input, progress, plan], next_cursor: null });
      }
    }
    return json({
      continuation_id: replacement ? "C1" : null,
      entries: replacement ? [output] : [input, progress, plan, output],
      boundary_entries: [input],
      turns: [turn],
      next_cursor: replacement ? "older" : null,
      earlier_turns_cursor: null,
      later_turns_cursor: null,
    });
  });
  mount(`/threads/${id}`);
  const message = await screen.findByText("Earlier progress");
  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  const reader = screen.getByRole("region", { name: "Work log" });
  await act(async () => {
    queries.setQueryData(["thread", id, "detail"], {
      ...threadDetail,
      continuation_id: "C1",
    });
  });
  await waitFor(() => expect(turnPages).toBe(2));
  expect(screen.queryByText("Loading turn…")).toBeNull();
  expect(screen.getByText("Earlier progress")).toBe(message);
  expect(screen.getByRole("region", { name: "Work log" })).toBe(reader);
  await act(async () => finish());
  await waitFor(() =>
    expect(queries.getQueryData(["thread", id, "history", "C1"])).toBeTruthy(),
  );
  expect(screen.queryByText("Loading turn…")).toBeNull();
  expect(screen.getByText("Earlier progress")).toBe(message);
  expect(screen.getByRole("region", { name: "Work log" })).toBe(reader);
  expect(
    screen
      .getByRole("button", { name: /Work log/ })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  expect(turnPages).toBe(2);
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
  const historyReads = reads.filter((path) =>
    path.endsWith("/transcript"),
  ).length;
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
    expect(reads.filter((path) => path.endsWith("/transcript"))).toHaveLength(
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

it("keeps shared Model selection responsive during a background detail read", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount(`/threads/${id}`);
  await user.click(
    await screen.findByRole("button", { name: "Agent & Model settings" }),
  );
  const model = () => screen.getByRole("button", { name: "Model" });
  await waitFor(() => expect(model().textContent).toContain("Primary model"));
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
    await user.click(model());
    await user.click(screen.getByRole("button", { name: "Other model" }));
    await waitFor(() => expect(model().textContent).toContain("Other model"));
    expect(await writes[0].json()).toEqual({
      expected_version: 1,
      patch: { default_model_id: "model-two" },
    });
  } finally {
    release();
    await act(() => refresh);
  }
});

it("generates an editable title suggestion and discards it on cancel", async () => {
  const fetcher = globalThis.fetch;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) =>
      request.url.endsWith("/title-suggestion")
        ? json("Checkout totals")
        : fetcher(request),
    ),
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount(`/threads/${id}?dialog=rename`);
  await user.click(
    await screen.findByRole("button", { name: "Generate title" }),
  );
  const title = await screen.findByDisplayValue("Checkout totals");
  fireEvent.change(title, { target: { value: "Checkout totals review" } });
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(writes.filter((request) => request.method === "PATCH")).toHaveLength(
    0,
  );
});

it("publishes a saved title before a follow-up read and leaves history untouched", async () => {
  const fetcher = globalThis.fetch;
  const detailPath = `/api/threads/${id}`;
  const detailKey = ["thread", id, "detail"];
  const historyReads = () =>
    reads.filter((path) => path.endsWith("/transcript")).length;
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

it("stages Coordinator locally, restores it and creates directly before Goal submission without confirmation", async () => {
  failure = "submit-reject";
  mount();
  await fill();
  await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  const toggle = screen.getByRole("switch", { name: "Coordinate agents" });
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(toggle);
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(toggle);
  if (!screen.queryByRole("switch", { name: "Goal" }))
    await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  fireEvent.click(screen.getByRole("switch", { name: "Goal" }));
  expect(writes).toHaveLength(0);
  expect(screen.queryByRole("dialog", { name: /coordinator/i })).toBeNull();
  const restored = new NewDraftStore();
  expect(restored.get(new Map()).composer.coordinator).toBe(true);
  restored.dispose();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Chat busy");
  expect(writes.map((request) => new URL(request.url).pathname)).toEqual([
    "/api/threads",
    `/api/threads/${id}/submit`,
  ]);
  expect(await writes[0].clone().json()).toMatchObject({
    thread_id: id,
    coordinator: true,
  });
  expect(await writes[1].clone().json()).toMatchObject({
    mode: "goal",
    parts: ["Build this"],
  });
  expect(
    screen.queryByRole("switch", { name: "Coordinate agents" }),
  ).toBeNull();
  expect(screen.getByText("Coordinator")).toBeTruthy();
  expect(values(drafts.get(id)!.doc).prompt).toBe("Build this");
  failure = null;
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(writes).toHaveLength(3));
  expect(new URL(writes[2].url).pathname).toBe(`/api/threads/${id}/submit`);
});

it("retains Coordinator intent across Project changes without falling back to ordinary submission", async () => {
  mount();
  await fill();
  if (!screen.queryByRole("switch", { name: "Coordinate agents" }))
    await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  fireEvent.click(screen.getByRole("switch", { name: "Coordinate agents" }));
  fireEvent.click(screen.getByRole("link", { name: "New without project" }));
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true),
  );
  expect(drafts.get(id)!.coordinator).toBe(true);
  if (!screen.queryByRole("switch", { name: "Coordinate agents" }))
    await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  fireEvent.click(screen.getByRole("switch", { name: "Coordinate agents" }));
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  expect(writes).toHaveLength(0);
});

it.each([true])(
  "creates a new project chat with its visible Coordinator choice (%s)",
  async (enabled) => {
    failure = "submit-reject";
    mount(path, false, true);
    await fill();
    const options = screen.getByRole("button", { name: "Chat options" });
    const mode = screen.getByRole("button", {
      name: "Turn off agent coordination",
    });
    expect(options.nextElementSibling).toBe(mode);
    if (!enabled) {
      await userEvent.click(mode);
      expect(document.activeElement).toBe(options);
      expect(mode.isConnected).toBe(false);
    }
    const restored = new NewDraftStore();
    const retained = restored.get(new Map(), false);
    expect(
      retained.composer.coordinator ?? retained.retainedCoordinatorDefault,
    ).toBe(enabled);
    restored.dispose();
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Chat busy");
    expect((await writes[0].clone().json()).coordinator).toBe(
      enabled ? true : undefined,
    );
  },
);

it.each([true])(
  "uses an explicit new-chat Coordinator default (%s)",
  async (enabled) => {
    failure = "submit-reject";
    mount(`${path}&coordinatorMode=${enabled}`, false, !enabled);
    await fill();
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Chat busy");
    expect((await writes[0].clone().json()).coordinator).toBe(
      enabled ? true : undefined,
    );
  },
);

it("does not preselect Coordinator for a projectless draft", async () => {
  failure = "submit-reject";
  mount(newConversationPath(), false, true);
  await fill("Without a project");
  await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  const toggle = screen.getByRole("switch", { name: "Coordinate agents" });
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Chat busy");
  expect(await writes[0].clone().json()).not.toHaveProperty("coordinator");
});

it("restores worker assignment and removes only ownership without losing the authored draft", async () => {
  mount(newConversationPath("project-one", ownerId), false, true);
  await fill();
  await screen.findByText("Managed by - Project manager");
  expect(
    screen.queryByRole("switch", { name: "Coordinate agents" }),
  ).toBeNull();
  expect(
    (screen.getByRole("combobox", { name: "Project" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  if (!screen.queryByRole("switch", { name: "Goal" }))
    await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  fireEvent.click(screen.getByRole("switch", { name: "Goal" }));
  const composer = drafts.get(id)!;
  act(() => {
    creations.current!.defaults.default_model_id = "model-two";
    composer.notify();
  });
  const restored = new NewDraftStore();
  const retained = restored.get(new Map());
  expect(retained.coordinatorThreadId).toBe(ownerId);
  expect(retained.composer.coordinator).toBe(false);
  restored.dispose();
  fireEvent.click(
    screen.getByRole("button", { name: "Remove Coordinator assignment" }),
  );
  expect(values(composer.doc).prompt).toBe("Build this");
  expect(creations.current!.defaults.default_model_id).toBe("model-two");
  expect(composer.mode).toBe("goal");
  expect(creations.current?.coordinatorThreadId).toBeUndefined();
  expect(
    screen
      .getByRole("switch", { name: "Coordinate agents" })
      .getAttribute("aria-checked"),
  ).toBe("false");
  expect(
    (screen.getByRole("combobox", { name: "Project" }) as HTMLButtonElement)
      .disabled,
  ).toBe(false);
  expect(writes).toHaveLength(0);
});

it("creates an owned worker directly and keeps fixed ownership after a rejected first Goal submission", async () => {
  failure = "submit-reject";
  mount(newConversationPath("project-one", ownerId));
  await fill();
  await screen.findByText("Managed by - Project manager");
  if (!screen.queryByRole("switch", { name: "Goal" }))
    await userEvent.click(screen.getByRole("button", { name: "Chat options" }));
  fireEvent.click(screen.getByRole("switch", { name: "Goal" }));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Chat busy");
  expect(await writes[0].clone().json()).toEqual({
    thread_id: id,
    defaults: { project_id: "project-one" },
    coordinator_thread_id: ownerId,
  });
  expect(await writes[1].clone().json()).toMatchObject({
    mode: "goal",
    parts: ["Build this"],
  });
  expect(
    screen.queryByRole("button", { name: "Remove Coordinator assignment" }),
  ).toBeNull();
  expect(
    screen.queryByRole("switch", { name: "Coordinate agents" }),
  ).toBeNull();
  expect(screen.getByText("Managed by - Project manager")).toBeTruthy();
  failure = null;
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(writes).toHaveLength(3));
  expect(
    writes.filter(
      (request) => new URL(request.url).pathname === "/api/threads",
    ),
  ).toHaveLength(1);
});

it("locks uncertain worker creation, reconciles its retained identity and never resubmits automatically", async () => {
  failure = "create";
  mount(newConversationPath("project-one", ownerId));
  await fill();
  await screen.findByText("Managed by - Project manager");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(
    "Unable to reach the server. Check your connection and try again.",
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Remove Coordinator assignment",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Search").textContent).toContain(
      `coordinator=${ownerId}`,
    ),
  );
  expect(creations.current?.defaults.project_id).toBe("project-one");
  failure = null;
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() =>
    expect(screen.getByLabelText("Location").textContent).toBe(
      `/threads/${id}`,
    ),
  );
  expect(writes).toHaveLength(1);
  await screen.findByText("Managed by - Project manager");
  expect(
    screen.queryByRole("button", { name: "Remove Coordinator assignment" }),
  ).toBeNull();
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
  const textbox = screen.getByRole("textbox", { name: "Message" });
  const originalReads = reads.length;
  await act(() => i18n.changeLanguage("zh-CN"));
  await screen.findByText("当前协调者无法用于此项目。请重试，或取消关联。");
  expect(screen.getByRole("textbox", { name: "消息" })).toBe(textbox);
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

it("shares cached ACP defaults across drafts, separately from overrides, and respects invalidation", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const acpKey = JSON.stringify(["acp-fixture", "project-one", null, null]);
  const baseKey = ["acp-agent-options", acpKey];
  const storageKey = "a13n-harness-ui.new-draft";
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
    if (catalogIncomplete) return json({ ...preview("", {}), options: [] });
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
  const storedFirstDraft = localStorage.getItem(storageKey)!;
  expect(postOptions).toHaveBeenCalledOnce();
  expect(getOptions).toHaveBeenCalledTimes(2);
  expect(queries.getQueryData(baseKey)).toEqual(preview("default", {}));

  function switchDraft(view: ReturnType<typeof mount>, stored?: string) {
    view.unmount();
    creations.dispose();
    if (stored) localStorage.setItem(storageKey, stored);
    else localStorage.removeItem(storageKey);
    creations = new NewDraftStore();
  }
  switchDraft(first);
  const second = mount();
  await waitFor(() => expect(trigger().textContent).toContain(baseLabel));
  expect(getOptions).toHaveBeenCalledTimes(2);
  expect(postOptions).toHaveBeenCalledOnce();

  switchDraft(second);
  baseLabel = "Default model after invalidation";
  await queries.invalidateQueries({ queryKey: baseKey });
  expect(getOptions).toHaveBeenCalledTimes(2); // No mounted observer.
  const third = mount();
  await waitFor(() => expect(trigger().textContent).toContain(baseLabel));
  expect(getOptions).toHaveBeenCalledTimes(3);

  switchDraft(third, storedFirstDraft);
  const overrideKey = ["new-acp-options"];
  queries.removeQueries({ queryKey: overrideKey });
  catalogIncomplete = true;
  mount();
  await waitFor(() => expect(postOptions).toHaveBeenCalledTimes(2));
  await waitFor(() =>
    expect(queries.isFetching({ queryKey: overrideKey })).toBe(0),
  );
  expect(
    JSON.parse(localStorage.getItem(storageKey)!).acp.selection.values,
  ).toEqual({
    model: "draft",
  });
  catalogIncomplete = false;
  await user.click(trigger());
  await waitFor(() => expect(trigger().textContent).toContain("Draft model"));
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
  expect(JSON.parse(localStorage.getItem(storageKey)!).acp).toBeUndefined();
}, 15_000);

it("preserves invalid ACP options until the previous creation attempt is ruled out", async () => {
  const storageKey = "a13n-harness-ui.new-draft";
  const savedAcp = {
    key: JSON.stringify(["acp-fixture", "project-one", null, null]),
    selection: { scope: "previous-scope", values: { model: "removed" } },
  };
  const draft = creations.current!;
  draft.defaults = { project_id: "project-one" };
  draft.attempted = true;
  draft.acp = savedAcp;
  draft.save();
  readMissing = true;

  const readOptions = vi.fn(
    (body: { selection?: typeof savedAcp.selection }) =>
      body.selection
        ? json(
            {
              error: {
                code: "acp_option_invalid",
                message: "Model unavailable",
              },
            },
            409,
          )
        : json({
            scope: "current-scope",
            selections: {},
            options: [
              {
                id: "model",
                name: "Model",
                category: "model",
                value: "default",
                choices: [{ value: "default", name: "Default model" }],
              },
            ],
          }),
  );
  const originalFetch = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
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
      return readOptions(await request.json());
    return originalFetch(input, init);
  });

  reload();
  const trigger = await screen.findByRole("button", {
    name: "Agent & Model settings",
  });
  await screen.findByText("Could not load Fixture options.");
  expect(screen.getByText("Model unavailable")).toBeTruthy();
  expect(trigger.querySelector("[data-acp-loading]")).toBeNull();
  expect(creations.current?.attempted).toBe(true);
  expect(creations.current?.acp).toEqual(savedAcp);

  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText("Could not load Fixture options.");
  expect(readOptions).toHaveBeenCalledTimes(2);
  expect(readOptions.mock.calls.map(([body]) => body.selection)).toEqual([
    savedAcp.selection,
    savedAcp.selection,
  ]);
  expect(JSON.parse(localStorage.getItem(storageKey)!).acp).toEqual(savedAcp);

  await userEvent.click(
    await screen.findByRole("button", { name: "Check chat status" }),
  );
  await screen.findByText(
    "No chat found. You can change projects now. Your input is saved here.",
  );
  await waitFor(() => expect(trigger.textContent).toContain("Default model"));
  expect(readOptions.mock.calls.map(([body]) => body.selection)).toEqual([
    savedAcp.selection,
    savedAcp.selection,
    undefined,
  ]);
  expect(creations.current?.attempted).toBe(false);
  expect(creations.current?.acp).toBeUndefined();
  expect(JSON.parse(localStorage.getItem(storageKey)!)).not.toHaveProperty(
    "acp",
  );
  expect(writes).toHaveLength(0);
});

it("blocks sending while ACP options load, authenticate, update, or fail on New Chat and isolates agent switches", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  let resolveOptions!: (response: Response) => void;
  let optionsResponse: (() => Promise<Response>) | undefined;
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
    if (pathname === "/api/acp-agents/acp-agy/options") {
      if (!(await request.clone().json()).selection)
        return optionsResponse
          ? optionsResponse()
          : new Promise<Response>((resolve) => {
              resolveOptions = resolve;
            });
      if (request.method === "POST")
        return optionPostResponse
          ? optionPostResponse()
          : json({
              scope: "s1",
              options: [
                {
                  id: "model",
                  name: "Model",
                  category: "model",
                  value: "m2",
                  choices: [
                    { name: "Model 1", value: "m1" },
                    { name: "Model 2", value: "m2" },
                  ],
                },
              ],
              selections: { model: "m2" },
            });
    }
    if (pathname === "/api/acp-agents/acp-other/options")
      return json({
        scope: "s-other",
        options: [
          {
            id: "model",
            name: "Model",
            category: "model",
            value: "m-other",
            choices: [{ name: "Other Model", value: "m-other" }],
          },
        ],
        selections: { model: "m-other" },
      });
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
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Hello ACP"));
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(send.title).toBe("Loading Antigravity options…");
  expect(screen.queryByText("Refresh chat status before sending.")).toBeNull();
  fireEvent.keyDown(screen.getByRole("textbox", { name: "Message" }), {
    key: "Enter",
  });
  expect(writes).toHaveLength(0);

  // Auth required error surfaces auth link + Retry, and Retry transitions immediately to loading.
  let resolveRetry!: (response: Response) => void;
  optionsResponse = () =>
    new Promise<Response>((resolve) => {
      resolveRetry = resolve;
    });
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

  fireEvent.click(within(authNotice).getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(send.title).toBe("Loading Antigravity options…"));
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(within(composerRegion).queryByRole("alert")).toBeNull();
  expect(trigger.querySelector("[data-acp-loading]")).toBeTruthy();

  // Resolve options -> Send unblocks and trigger spinner clears.
  await act(async () => {
    resolveRetry(
      json({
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
        selections: { model: "m1" },
      }),
    );
  });
  await waitFor(() => expect(send.disabled).toBe(false));
  expect(trigger.querySelector("[data-acp-loading]")).toBeNull();

  // Option update failure shows Retry + Keep current; Keep current unblocks Send.
  let resolveUpdate!: (response: Response) => void;
  optionPostResponse = () =>
    new Promise<Response>((resolve) => {
      resolveUpdate = resolve;
    });
  await user.click(trigger);
  await user.click(await screen.findByRole("button", { name: "Model" }));
  await user.click(await screen.findByRole("button", { name: "Model 2" }));
  await waitFor(() => expect(send.title).toBe("Updating Antigravity options…"));
  expect(send.disabled).toBe(true);
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(trigger.querySelector("[data-acp-loading]")).toBeTruthy();
  await act(async () => {
    resolveUpdate(json({ error: { message: "Model quota exhausted" } }, 400));
  });
  const updateNotice = await within(composerRegion).findByRole("alert");
  expect(updateNotice.textContent).toContain(
    "Could not update Antigravity options.",
  );
  expect(within(updateNotice).getByText("Model quota exhausted")).toBeTruthy();
  expect(send.disabled).toBe(true);

  // Switching to another ACP agent does not inherit the failed option update.
  await user.click(screen.getByRole("button", { name: "Agent" }));
  await user.click(await screen.findByRole("button", { name: /Other ACP/ }));
  await waitFor(() => expect(send.disabled).toBe(false));
  expect(
    screen.queryByText("Could not update Antigravity options."),
  ).toBeNull();

  // Switch back, fail update again, then Keep current to unblock.
  await user.click(screen.getByRole("button", { name: "Agent" }));
  await user.click(await screen.findByRole("button", { name: /Antigravity/ }));
  await waitFor(() => expect(send.disabled).toBe(false));
  optionPostResponse = async () =>
    json({ error: { message: "Temporary failure" } }, 500);
  await user.click(await screen.findByRole("button", { name: "Model" }));
  await user.click(await screen.findByRole("button", { name: "Model 2" }));
  await screen.findByText("Could not update Antigravity options.");
  fireEvent.click(screen.getByRole("button", { name: "Keep current" }));
  await waitFor(() => expect(send.disabled).toBe(false));

  // After thread creation fails on submit (draft.created === true), ACP gate unlocks retry.
  failure = "submit-reject";
  fireEvent.click(send);
  await screen.findByText("Chat busy");
  expect(creations.current!.created).toBe(true);
  expect(send.disabled).toBe(false);
});

it("prioritizes preview loading over coordinator warnings when coordinatorByDefault is enabled", async () => {
  let resolvePreview!: (response: Response) => void;
  const originalFetch = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    if (new URL(request.url).pathname.endsWith("configuration-preview"))
      return new Promise<Response>((resolve) => {
        resolvePreview = resolve;
      });
    return originalFetch(input, init);
  });

  mount(newConversationPath("project-one"), false, true);
  // Force past opening gate by clicking continue or waiting; first inject input after mount.
  act(() => drafts.get(id)!.doc.getText("text").insert(0, "Plan work"));
  await act(async () => {
    resolvePreview(
      json({
        configuration: {
          project_id: "project-one",
          agent_source: { kind: "agent", id: "agent-one" },
          environment_profile_id: "environment-native",
        },
      }),
    );
  });
  await screen.findByRole("heading", { name: "What can I help with?" });
  // Now switch project to trigger a new pending preview while coordinator is enabled.
  let resolveSecondPreview!: (response: Response) => void;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    if (new URL(request.url).pathname.endsWith("configuration-preview"))
      return new Promise<Response>((resolve) => {
        resolveSecondPreview = resolve;
      });
    return originalFetch(input, init);
  });
  fireEvent.click(screen.getByRole("link", { name: "New in second project" }));
  const composerRegion = screen.getByRole("region", {
    name: "Message composer",
  });
  const send = within(composerRegion).getByRole<HTMLButtonElement>("button", {
    name: "Send",
  });
  await waitFor(() => expect(send.title).toBe("Updating chat settings…"));
  expect(send.disabled).toBe(true);
  expect(within(composerRegion).queryByRole("status")).toBeNull();
  expect(screen.queryByText(/Choose a project.*coordinate agents/)).toBeNull();
  await act(async () => {
    resolveSecondPreview(
      json({
        configuration: {
          project_id: "project-two",
          agent_source: { kind: "agent", id: "agent-one" },
          environment_profile_id: "environment-native",
        },
      }),
    );
  });
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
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
  const originalFetch = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const pathname = new URL(request.url).pathname;
    if (
      request.method === "POST" &&
      /\/(steer|cancel|submit)$/.test(pathname)
    ) {
      actions.push(pathname);
      return json({ receipt_id: "receipt-live", accepted: false });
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
  expect(
    (screen.getByRole("button", { name: "Send" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
});

it.each([newConversationPath("project-one", ownerId)])(
  "clears mounted Coordinator assignment immediately when discardDeleted runs on %s",
  async (initialPath) => {
    if (initialPath === "/") {
      const seed = creations.get(drafts);
      seed.defaults = { project_id: "project-one" };
      seed.coordinatorThreadId = ownerId;
      seed.save();
    }
    mount(initialPath);
    await screen.findByText("Managed by - Project manager");
    act(() => {
      creations.discardDeleted(ownerId);
    });
    await waitFor(() =>
      expect(screen.queryByText("Managed by - Project manager")).toBeNull(),
    );
    expect(creations.current?.coordinatorThreadId).toBeUndefined();
  },
);

it.each([
  [
    "coordinator",
    `/api/threads/${ownerId}`,
    true,
    /The coordinator must be available/,
  ],
  [
    "preview",
    "/api/threads/configuration-preview",
    false,
    /Review chat settings before sending/,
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
      newConversationPath("project-one", assigned ? ownerId : undefined),
      false,
      false,
      null,
      async () => {
        throw new NetworkError(null);
      },
    );
    act(() =>
      drafts.get(id)!.doc.getText("text").insert(0, "Retain this prompt"),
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
