import { displayFixture } from "./test-display-fixture";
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
import * as Y from "yjs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import {
  ApiError,
  NetworkError,
  type Schema,
  type Transport,
} from "../transport/client";
import { GuestAccessContext, TransportContext } from "../transport/context";
import { preferenceStorageKey } from "../shell/preferences";
import { Conversation } from "./conversation";
import { acpOptionsKey } from "./acp-options";
import { ComposerDrafts } from "./composer";
import { encode, ThreadDraft } from "./draft";
import { previewInput } from "./local-input";

vi.mock("./live-threads", async () => {
  const { FocusDisplay } = await import("./stream");
  const snapshot = {
    display: new FocusDisplay(),
    connection: "Loading current output",
    reconnections: 0,
    revision: 0,
  };
  return {
    useLiveThread: () => snapshot,
    useLiveThreadControl: () => snapshot,
  };
});

it("retains an accepted input when the following detail read fails, without resending it", async () => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const GET = vi.fn().mockRejectedValue(new NetworkError(null));
  const POST = vi.fn();
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.localInputs = [
    {
      id: "accepted",
      action: "send",
      state: "accepted",
      parts: previewInput("accepted", ["Your first message"]),
    },
  ];
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { GET, POST } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([["created", draft]])}>
          <MemoryRouter>
            <Conversation
              threadId="created"
              profile={{ display_name: "Tester", color: "#666666" }}
              unauthorized={() => {}}
            />
          </MemoryRouter>
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  try {
    await screen.findByText(/Unable to reach the server/);
    expect(
      screen.getAllByRole("alert").map((node) => node.textContent),
    ).toEqual([expect.stringContaining("Unable to reach the server")]);
    expect(screen.getByText("Your first message")).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "Message composer" }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("region", { name: "Chat unavailable" }),
    ).toBeNull();
    expect(draft.localInputs[0].state).toBe("accepted");
    expect(POST).not.toHaveBeenCalled();
  } finally {
    view.unmount();
    query.clear();
    draft.doc.destroy();
  }
});

beforeEach(() => {
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => new DOMRect(),
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("owns a missing chat once despite dependent failures, keeps unsent input, and retries only the read", async () => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const error = new ApiError("Thread does not exist.", 400, "thread_missing");
  const GET = vi.fn().mockRejectedValue(error);
  const POST = vi.fn();
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.doc.getText("text").insert(0, "Keep this unsent input");
  draft.error = error.message;
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { GET, POST } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([["missing", draft]])}>
          <MemoryRouter>
            <Conversation
              threadId="missing"
              profile={{ display_name: "Tester", color: "#666666" }}
              unauthorized={() => {}}
            />
          </MemoryRouter>
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  try {
    await screen.findByRole("heading", { name: "Chat not found" });
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.queryByText("Thread does not exist.")).toBeNull();
    expect(
      screen.queryByText(
        /Loading current output|Loading saved history|Refresh agent/,
      ),
    ).toBeNull();
    expect(
      screen.queryByRole("region", { name: "Message composer" }),
    ).toBeNull();
    expect(
      screen.getByText("Your unsent input is still in this tab."),
    ).toBeTruthy();
    const reads = () =>
      GET.mock.calls.filter(([path]) => path === "/api/threads/{thread_id}")
        .length;
    expect(reads()).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(reads()).toBe(2));
    expect(POST).not.toHaveBeenCalled();
    expect(draft.doc.getText("text").toString()).toBe("Keep this unsent input");
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(
      screen.getByRole("link", { name: "New chat" }).getAttribute("href"),
    ).toBe("/");
  } finally {
    view.unmount();
    query.clear();
    draft.doc.destroy();
  }
});

it.each([
  "acp_catalog_unavailable",
  "acp_model_unavailable",
  "acp_option_invalid",
  "acp_auth_required",
  "execution_outcome_unknown",
  "cancelled",
])("shows durable pending prompt recovery for %s", async (code) => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const threadId = "acp-chat";
  const cold = code === "acp_catalog_unavailable";
  const auth = code === "acp_auth_required";
  const unknown = code === "execution_outcome_unknown";
  const cancelled = code === "cancelled";
  const started = "2026-01-02T00:00:00Z";
  const failed =
    code === "acp_catalog_unavailable"
      ? "The ACP Agent did not provide a model catalog. Check the agent service or network."
      : code === "acp_model_unavailable"
        ? "The ACP Agent has no model selected. Choose a model before sending."
        : cancelled
          ? "Stopped before the message was added to the conversation."
          : "The operation did not finish.";
  const original = "Original accepted send";
  const attachment = {
    attachment_id: "attachment-one",
    name: "notes.txt",
    media_type: "text/plain",
    size: 12,
  };
  const cached = [
    {
      id: "model",
      name: "Model",
      category: "model",
      value: "cached",
      choices: [{ value: "cached", name: "Cached Model" }],
    },
  ];
  const optionsKey = acpOptionsKey(threadId, "acp-agy");
  const continuation = "previous";
  const GET = vi.fn(async (path: string) => {
    if (path === "/api/selectors")
      return {
        data: {
          agents: [
            {
              agent_id: "acp-agy",
              kind: "acp_agent",
              name: "ACP peer",
              preset: "antigravity",
            },
          ],
          models: [],
          environments: [],
        },
      };
    if (path === "/api/configuration/sources")
      return {
        data: {
          sources: auth
            ? [
                {
                  resource_kind: "acp_agent",
                  resource_ids: ["acp-agy"],
                  relative_path: "acp_agents/example.yaml",
                },
              ]
            : [],
        },
      };
    if (path.endsWith("/{attachment_id}/metadata")) return { data: attachment };
    if (path === "/api/threads/{thread_id}")
      return {
        data: {
          thread: {
            thread_id: threadId,
            title: "ACP chat",
            role: "ordinary",
            archived: false,
            metadata_version: 1,
            root_activity: { state: "inactive" },
            configuration: {
              version: 1,
              agent_source: { kind: "acp_agent", id: "acp-agy" },
              local_roots: [],
            },
            completion: { version: 1, continuation_id: continuation },
            last_execution: {
              execution_id: "receipt-1",
              status: unknown ? "unknown" : cancelled ? "cancelled" : "failed",
              submitted_at: started,
              error_code: code,
              error_message: failed,
            },
          },
          continuation_id: continuation,
          pending_prompt: {
            execution_id: "receipt-1",
            source_id: "input_saved",
            parts: [
              original,
              ...(auth || cancelled
                ? [{ attachment_id: attachment.attachment_id }]
                : []),
            ],
            can_retry: auth || cancelled,
          },
          available_actions: ["run"],
          model_display: {
            external: true,
            model_identity: "antigravity",
            model_name: cold ? null : "Saved Model",
            model_id: cold ? null : cached[0].value,
          },
        },
      };
    if (path === "/api/operations/{receipt_id}") {
      if (unknown || cancelled)
        throw new ApiError("No retained operation", 404, "operation_missing");
      return {
        data: {
          receipt: {
            receipt_id: "receipt-1",
            submitted_at: started,
            thread_id: threadId,
          },
          status: "failed",
          failure: { code, message: failed },
          outcome: null,
        },
      };
    }
    if (path === "/api/threads/{thread_id}/display")
      return {
        data: displayFixture({ entries: [], turns: [], next_cursor: null }),
      };
    if (path === "/api/threads/{thread_id}/work")
      return {
        data: { tasks: { completed: 0, total: 0 }, notes: { total: 0 } },
      };
    if (path === "/api/threads/{thread_id}/acp-options") {
      if (cold) throw new ApiError("No catalog in preview", 409, code);
      return { data: cached };
    }
    return { data: [] };
  });
  const POST = vi.fn(async () => ({
    data: {
      receipt_id: "receipt-2",
      thread_id: threadId,
      submitted_at: started,
    },
  }));
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  if (!cold) query.setQueryData(optionsKey, cached);
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  const newer = "A newer unsent draft";
  if (!cancelled) draft.doc.getText("text").insert(0, newer);
  draft.receive({
    draft_id: "draft-acp",
    participant_id: "owner",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={
          {
            client: { GET, POST },
            signal: new AbortController().signal,
          } as unknown as Transport
        }
      >
        <ComposerDrafts value={new Map([[threadId, draft]])}>
          <MemoryRouter>
            <Conversation
              threadId={threadId}
              profile={{ display_name: "Owner", color: "#666666" }}
              unauthorized={() => {}}
            />
          </MemoryRouter>
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  try {
    await screen.findByText(original);
    expect(screen.queryByText("What are we working on?")).toBeNull();
    expect(screen.queryByText("No messages yet")).toBeNull();
    if (cancelled) {
      expect((await screen.findByText(failed)).getAttribute("role")).toBe(
        "status",
      );
      expect(screen.queryByRole("alert")).toBeNull();
      fireEvent.click(
        screen.getByRole("button", { name: "Restore to composer" }),
      );
      await waitFor(() =>
        expect(draft.doc.getText("text").toString()).toContain(original),
      );
      expect(draft.doc.getMap("attachments").size).toBe(1);
      expect(POST).not.toHaveBeenCalled();
      return;
    }
    if (unknown)
      expect(await screen.findByText("Execution outcome unknown")).toBeTruthy();
    const notice = (await screen.findByText(failed)).closest(
      "[role=alert]",
    )! as HTMLElement;
    const send = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    expect(within(notice).getByRole("button", { name: "Copy" })).toBeTruthy();
    const append = within(notice).getByRole("button", {
      name: "Append to composer",
    });
    if (auth) {
      expect(
        within(notice).getByRole("link", { name: "Open Agent authentication" }),
      ).toBeTruthy();
      fireEvent.click(append);
      await waitFor(() =>
        expect(draft.doc.getText("text").toString()).toContain(
          `${newer}\n\n${original}`,
        ),
      );
      expect(draft.doc.getMap("attachments").size).toBe(1);
      expect(POST).not.toHaveBeenCalled();
      const appended = draft.doc.getText("text").toString();
      fireEvent.click(within(notice).getByRole("button", { name: "Retry" }));
      await waitFor(() =>
        expect(POST).toHaveBeenCalledWith(
          "/api/threads/{thread_id}/submit",
          expect.objectContaining({
            body: {
              retry_of: "receipt-1",
              source_id: expect.stringMatching(/^input_/),
            },
          }),
        ),
      );
      expect(draft.doc.getText("text").toString()).toBe(appended);
      return;
    }
    expect(within(notice).queryByRole("button", { name: "Retry" })).toBeNull();
    if (unknown) return;
    expect(send.disabled).toBe(false);
    const optionCalls = () =>
      GET.mock.calls.filter(([path]) => path.endsWith("/acp-options"));
    expect(optionCalls()).toHaveLength(0);
    const picker = screen.getByRole("button", {
      name: "Agent & Model settings",
    });
    if (cold) {
      fireEvent.click(picker);
      await waitFor(() => expect(screen.getAllByText(failed)).toHaveLength(2));
      expect(optionCalls()).toHaveLength(1);
      expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
      expect(picker.querySelector("[data-acp-loading]")).toBeNull();
      fireEvent.click(picker);
    } else {
      expect(picker.textContent).toBe("Cached Model");
    }
    expect(draft.doc.getText("text").toString()).toBe(newer);
    expect(POST).not.toHaveBeenCalled();
    fireEvent.click(send);
    await waitFor(() =>
      expect(POST).toHaveBeenCalledWith(
        "/api/threads/{thread_id}/submit",
        expect.objectContaining({
          body: expect.objectContaining({ parts: [newer] }),
        }),
      ),
    );
  } finally {
    view.unmount();
    query.clear();
    draft.doc.destroy();
  }
});

it("keeps owner and shared-route scroll positions separate for the same chat", async () => {
  const threadId = "scroll-isolation";
  const ownerKey = preferenceStorageKey(`scroll.${threadId}`);
  const guestKey = preferenceStorageKey(
    `share.scroll-share.scroll.${threadId}`,
  );
  const sharedAccess = {
    grant: { share_id: "scroll-share", permission: "view" },
  } as Schema<"ShareAccess">;
  const GET = vi.fn(async (path: string) => {
    if (path === "/api/selectors")
      return { data: { agents: [], models: [], environments: [] } };
    if (path === "/api/threads/{thread_id}")
      return {
        data: {
          thread: {
            thread_id: threadId,
            title: "Scroll together",
            role: "ordinary",
            archived: false,
            root_activity: { state: "inactive" },
            configuration: {
              agent_source: { kind: "agent", id: "assistant" },
            },
          },
          continuation_id: "saved",
          available_actions: [],
        },
      };
    if (path === "/api/threads/{thread_id}/display")
      return {
        data: displayFixture({ entries: [], turns: [], next_cursor: null }),
      };
    throw new ApiError("Not part of this fixture", 404);
  });
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const mountRoute = async (guest: boolean) => {
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const draft = new ThreadDraft();
    vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
    const view = render(
      <QueryClientProvider client={query}>
        <TransportContext
          value={
            {
              client: { GET },
              shareId: guest ? "scroll-share" : undefined,
            } as unknown as Transport
          }
        >
          <GuestAccessContext value={guest ? sharedAccess : null}>
            <ComposerDrafts value={new Map([[threadId, draft]])}>
              <MemoryRouter
                basename={guest ? "/share/scroll-share" : "/"}
                initialEntries={[
                  `${guest ? "/share/scroll-share" : ""}/threads/${threadId}`,
                ]}
              >
                <Conversation
                  threadId={threadId}
                  profile={{ display_name: "Tester", color: "#666666" }}
                  unauthorized={() => {}}
                />
              </MemoryRouter>
            </ComposerDrafts>
          </GuestAccessContext>
        </TransportContext>
      </QueryClientProvider>,
    );
    const reader = await waitFor(() => {
      const transcript = view.container.querySelector(
        '[data-harness-region="transcript"]',
      );
      expect(transcript?.parentElement).toBeTruthy();
      return transcript!.parentElement!;
    });
    Object.defineProperties(reader, {
      clientHeight: { value: 600 },
      scrollHeight: { value: 1400 },
    });
    return {
      reader,
      close: () => {
        view.unmount();
        query.clear();
        draft.doc.destroy();
      },
    };
  };
  try {
    const owner = await mountRoute(false);
    fireEvent.wheel(owner.reader, { deltaY: -10 });
    owner.reader.scrollTop = 111;
    owner.close();
    expect(JSON.parse(localStorage.getItem(ownerKey)!)).toMatchObject({
      top: 111,
      follow: false,
    });
    const guest = await mountRoute(true);
    expect(guest.reader.scrollTop).not.toBe(111);
    fireEvent.wheel(guest.reader, { deltaY: -10 });
    guest.reader.scrollTop = 222;
    guest.close();
    expect(JSON.parse(sessionStorage.getItem(guestKey)!)).toMatchObject({
      top: 222,
      follow: false,
    });
    const reopened = await mountRoute(false);
    await waitFor(() => expect(reopened.reader.scrollTop).toBe(111));
    reopened.close();
  } finally {
    localStorage.removeItem(ownerKey);
    sessionStorage.removeItem(guestKey);
  }
});

it("never blocks a prompt-permitted guest on an ACP thread", async () => {
  const { GuestAccessContext } = await import("../transport/context");
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const GET = vi.fn(async (path: string) => {
    if (path === "/api/threads/{thread_id}")
      return {
        data: {
          thread: {
            thread_id: "guest-acp",
            title: "Shared ACP",
            role: "ordinary",
            archived: false,
            metadata_version: 1,
            root_activity: { state: "inactive" },
            configuration: {
              version: 1,
              agent_source: { kind: "acp_agent", id: "acp-agy" },
              local_roots: [],
            },
          },
          continuation_id: "c1",
          available_actions: ["run"],
        },
      };
    if (path === "/api/threads/{thread_id}/display")
      return {
        data: displayFixture({ entries: [], turns: [], next_cursor: null }),
      };
    if (path === "/api/threads/{thread_id}/work")
      return {
        data: { tasks: { completed: 0, total: 0 }, notes: { total: 0 } },
      };
    if (path === "/api/threads/{thread_id}/acp-options")
      throw new Error("Guest must not fetch ACP options");
    return { data: {} };
  });
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  draft.doc.getText("text").insert(0, "Guest prompt");
  draft.receive({
    draft_id: "draft-guest",
    participant_id: "guest",
    participants: {},
    update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
  });
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={
          {
            shareId: "share-1",
            client: { GET, POST: vi.fn() },
          } as unknown as Transport
        }
      >
        <GuestAccessContext
          value={
            {
              grant: {
                share_id: "share-1",
                thread_id: "guest-acp",
                permission: "prompt",
              },
            } as never
          }
        >
          <ComposerDrafts value={new Map([["guest-acp", draft]])}>
            <MemoryRouter>
              <Conversation
                threadId="guest-acp"
                profile={{ display_name: "Guest", color: "#666666" }}
                unauthorized={() => {}}
              />
            </MemoryRouter>
          </ComposerDrafts>
        </GuestAccessContext>
      </TransportContext>
    </QueryClientProvider>,
  );
  try {
    const send = (await screen.findByRole("button", {
      name: "Send",
    })) as HTMLButtonElement;
    await waitFor(() => expect(send.disabled).toBe(false));
    expect(
      GET.mock.calls.some(
        ([path]) => path === "/api/threads/{thread_id}/acp-options",
      ),
    ).toBe(false);
  } finally {
    view.unmount();
    query.clear();
    draft.doc.destroy();
  }
});

it.each(["conflict", "unknown", "shared"] as const)(
  "reconciles End Goal without retry or draft writes (%s)",
  async (outcome) => {
    vi.stubGlobal("matchMedia", () => ({
      matches: false,
      addEventListener() {},
      removeEventListener() {},
    }));
    const threadId = "coordinator";
    const detail = {
      continuation_id: "waiting-head",
      available_actions: ["run"],
      thread: {
        thread_id: threadId,
        title: "Release review",
        role: "coordinator",
        root_activity: { state: "inactive" },
        configuration: {
          version: 1,
          agent_source: { kind: "live" },
          local_roots: [],
        },
        goal: {
          status: "waiting",
          objective: "Check the release",
          iteration: 0,
          max_iterations: 5,
        },
      },
    };
    let current = detail;
    const GET = vi.fn(async (path: string) => {
      if (path === "/api/threads/{thread_id}") return { data: current };
      if (path === "/api/threads/{thread_id}/display")
        return {
          data: displayFixture({ entries: [], turns: [], next_cursor: null }),
        };
      throw new ApiError("Not part of this fixture", 404);
    });
    let reject!: (error: Error) => void;
    const POST = vi.fn(
      () =>
        new Promise((_resolve, fail) => {
          reject = fail;
        }),
    );
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: 2 } },
    });
    const draft = new ThreadDraft();
    draft.doc.getText("text").insert(0, "Keep my draft");
    vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
    const { unmount } = render(
      <QueryClientProvider client={query}>
        <TransportContext
          value={
            {
              client: { GET, POST },
              shareId: outcome === "shared" ? "share" : undefined,
            } as unknown as Transport
          }
        >
          <ComposerDrafts value={new Map([[threadId, draft]])}>
            <MemoryRouter>
              <Conversation
                threadId={threadId}
                profile={{ display_name: "Tester", color: "#666666" }}
                unauthorized={() => {}}
              />
            </MemoryRouter>
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>,
    );
    try {
      if (outcome === "shared") {
        await waitFor(() =>
          expect(query.getQueryData(["thread", threadId, "detail"])).toEqual(
            detail,
          ),
        );
        expect(screen.queryByRole("button", { name: "End Goal" })).toBeNull();
        expect(POST).not.toHaveBeenCalled();
        return;
      }
      fireEvent.click(
        await screen.findByRole("button", {
          name: "Inspect Goal: Waiting for workers",
        }),
      );
      fireEvent.click(
        within(screen.getByRole("dialog", { name: "Goal" })).getByRole(
          "button",
          { name: "End Goal" },
        ),
      );
      await waitFor(() =>
        expect(POST).toHaveBeenCalledWith(
          "/api/threads/{thread_id}/cancel-goal",
          {
            params: { path: { thread_id: threadId } },
            body: { expected_continuation_id: "waiting-head" },
          },
        ),
      );
      act(() => {
        draft.mode = "worktree";
      });
      current = {
        ...detail,
        continuation_id: "new-head",
        thread: {
          ...detail.thread,
          goal: { ...detail.thread.goal, status: "cancelled" },
        },
      };
      reject(
        outcome === "conflict"
          ? new ApiError("The selected Goal is no longer waiting", 409)
          : new NetworkError(null),
      );
      await screen.findByRole("button", { name: "Inspect Goal: Cancelled" });
      expect(
        GET.mock.calls.filter(([path]) => path === "/api/threads/{thread_id}"),
      ).toHaveLength(2);
      expect(POST).toHaveBeenCalledOnce();
      expect(draft.mode).toBe("worktree");
      expect(draft.doc.getText("text").toString()).toBe("Keep my draft");
    } finally {
      unmount();
      query.clear();
      draft.doc.destroy();
    }
  },
);
