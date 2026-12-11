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
import * as Y from "yjs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { ApiError, NetworkError, type Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { Conversation } from "./conversation";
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

it("retries the exact accepted ACP input after a top-level failure without consuming a newer draft", async () => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const threadId = "acp-retry";
  const started = "2026-01-02T00:00:00Z";
  const original = "The original send";
  const newer = "A newer unsent draft";
  const failed = "The peer has no model selected.";
  const selector = { id: "model", name: "Model", category: "model" };
  let recovered = false;
  let optionsReads = 0;
  const GET = vi.fn(
    async (
      path: string,
      options?: { params: { path: { receipt_id: string } } },
    ) => {
      if (path === "/api/selectors")
        return { data: { agents: [], models: [], environments: [] } };
      if (path === "/api/configuration/sources")
        return { data: { sources: [] } };
      if (
        path === "/api/threads/{thread_id}/tool-executions" ||
        path === "/api/threads/{thread_id}/acp-commands" ||
        path === "/api/inbox/threads/{thread_id}"
      )
        return { data: [] };
      if (path === "/api/threads/{thread_id}")
        return {
          data: {
            thread: {
              thread_id: threadId,
              title: "ACP retry",
              role: "ordinary",
              archived: false,
              metadata_version: 1,
              root_activity: { state: "inactive" },
              configuration: {
                version: 1,
                agent_source: { kind: "acp_agent", id: "acp-agy" },
                local_roots: [],
              },
              completion: { version: 1, continuation_id: "previous" },
              // Detail has not observed the failed operation yet.
              last_execution: {
                execution_id: "previous",
                status: "completed",
                submitted_at: "2026-01-01T00:00:00Z",
              },
            },
            continuation_id: "previous",
            available_actions: ["run"],
            model_display: {
              external: true,
              model_identity: "antigravity",
              model_name: "Saved Model",
              model_id: "saved",
              thinking_summary: "High",
            },
          },
        };
      if (path === "/api/operations/{receipt_id}")
        return {
          data: {
            receipt: {
              receipt_id: options?.params.path.receipt_id,
              submitted_at: started,
              thread_id: threadId,
            },
            status: "failed",
            failure: { code: "acp_model_unavailable", message: failed },
            outcome: null,
          },
        };
      if (path === "/api/threads/{thread_id}/acp-options") {
        optionsReads += 1;
        return {
          data: [
            recovered
              ? {
                  ...selector,
                  value: "recovered",
                  choices: [{ value: "recovered", name: "Recovered Model" }],
                }
              : { ...selector, value: "", choices: [] },
          ],
        };
      }
      if (path === "/api/threads/{thread_id}/transcript")
        return { data: { entries: [], turns: [], next_cursor: null } };
      throw new ApiError("Not part of this fixture", 404);
    },
  );
  const POST = vi.fn(async (_path: string, request: { body: unknown }) => {
    return {
      data: {
        receipt_id: `receipt-${POST.mock.calls.length}`,
        thread_id: threadId,
        submitted_at: started,
      },
    };
  });
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  const syncDraft = () =>
    draft.receive({
      draft_id: "draft-acp-retry",
      participant_id: "owner",
      participants: {},
      update_base64: encode(Y.encodeStateAsUpdate(draft.doc)),
    });
  draft.doc.getText("text").insert(0, original);
  syncDraft();
  const view = render(
    <QueryClientProvider client={query}>
      <TransportContext
        value={{ client: { GET, POST } } as unknown as Transport}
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
    const send = await screen.findByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    await waitFor(() => expect(send.disabled).toBe(false));
    fireEvent.click(send);
    const notice = (await screen.findByText(failed)).closest(
      "[role=alert]",
    )! as HTMLElement;
    const retry = within(notice).getByRole<HTMLButtonElement>("button", {
      name: "Retry",
    });
    await screen.findByText(/No model is available/);
    expect(retry.disabled).toBe(true);
    const picker = screen.getByRole("button", {
      name: "Agent & Model settings",
    });
    expect(picker.textContent).not.toMatch(/Saved Model|High/);
    act(() => {
      draft.doc.getText("text").insert(0, newer);
      syncDraft();
    });
    recovered = true;
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await user.click(picker);
    await waitFor(() => expect(optionsReads).toBeGreaterThan(1));
    await waitFor(() => expect(retry.disabled).toBe(false));
    await user.keyboard("{Escape}");
    fireEvent.click(retry);
    await waitFor(() => expect(POST).toHaveBeenCalledTimes(2));
    expect(POST.mock.calls[1][1].body).toMatchObject({ parts: [original] });
    expect(POST.mock.calls[1][1].body).not.toHaveProperty("draft");
    await waitFor(() => {
      expect(draft.submission).toMatchObject({
        kind: "accepted",
        receipt: "receipt-2",
        retryParts: [original],
      });
      expect(GET).toHaveBeenCalledWith(
        "/api/operations/{receipt_id}",
        expect.objectContaining({
          params: { path: { receipt_id: "receipt-2" } },
        }),
      );
    });
    expect(draft.doc.getText("text").toString()).toBe(newer);
    expect(draft.localInputs).toEqual([]);
  } finally {
    view.unmount();
    query.clear();
    draft.doc.destroy();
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
    if (path === "/api/threads/{thread_id}/transcript")
      return { data: { entries: [], turns: [], next_cursor: null } };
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
