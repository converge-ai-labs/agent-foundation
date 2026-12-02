// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { type Schema, type Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { ComposerDrafts } from "./composer";
import { Conversation } from "./conversation";
import { ThreadDraft } from "./draft";
import { FocusDisplay } from "./stream";

const live = vi.hoisted(() => ({ revision: 0 }));
vi.mock("./live-threads", () => ({
  useLiveThread: () => ({ display, connection: "Connected", ...live }),
  useLiveThreadControl: () => ({ display, connection: "Connected", ...live }),
}));

const missing = "This Inbox item is not in the chat's current history.";
const display = new FocusDisplay();
const runId = "run-active";
const callId = "call-post";
const postInput = {
  kind: "result",
  title: "Ready",
  message: "Draft complete.",
};

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal("CSS", { escape: (text: string) => text });
  Object.defineProperties(Range.prototype, {
    getClientRects: { configurable: true, value: () => [] },
    getBoundingClientRect: { configurable: true, value: () => new DOMRect() },
  });
  display.reset();
  display.runId = runId;
  display.baseContinuation = null;
  display.blocks.set("reply", {
    id: "reply",
    kind: "assistant",
    text: "Streaming final reply",
  });
  live.revision = 0;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderJump(location: Schema<"InboxLocation">, toolCallId = callId) {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const draft = new ThreadDraft();
  vi.spyOn(draft, "connect").mockReturnValue({ presence() {}, close() {} });
  const drafts = new Map([["thread", draft]]);
  const thread = {
    thread_id: "thread",
    role: "ordinary",
    title: "Inbox chat",
    configuration: {
      version: 1,
      agent_source: { kind: "agent", id: "assistant" },
    },
    root_activity: { state: "running", run_id: runId },
  };
  let transcript = {
    entries: [] as Schema<"TranscriptEntry">[],
    turns: [],
    continuation_id: "initial:empty",
  };
  const GET = vi.fn(async (path: string) => ({
    data:
      path === "/api/inbox/{item_id}/location"
        ? location
        : path === "/api/threads/{thread_id}"
          ? { thread, continuation_id: null }
          : path.endsWith("/transcript")
            ? transcript
            : path.endsWith("/links")
              ? { links: [] }
              : path.endsWith("/selectors")
                ? { agents: [], models: [] }
                : path.endsWith("/work")
                  ? {
                      tasks: { total: 0, completed: 0 },
                      notes: { total: 0 },
                      children: { running: 0, succeeded: 0 },
                    }
                  : [],
  }));
  const PATCH = vi
    .fn()
    .mockResolvedValue({ data: { tool_call_id: toolCallId } });
  const transport = { client: { GET, PATCH } } as unknown as Transport;
  function Page() {
    const route = useLocation();
    return (
      <>
        <output aria-label="Inbox URL">{route.search || "Cleared"}</output>
        <Conversation
          threadId="thread"
          profile={{ display_name: "Tester", color: "#666666" }}
          unauthorized={() => {}}
        />
      </>
    );
  }
  function ui() {
    return (
      <QueryClientProvider client={query}>
        <TransportContext value={transport}>
          <ComposerDrafts value={drafts}>
            <MemoryRouter initialEntries={["/chat/thread?inbox=item"]}>
              <Page />
            </MemoryRouter>
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>
    );
  }
  const view = render(ui());
  return {
    PATCH,
    update: () => {
      live.revision++;
      view.rerender(ui());
    },
    finish: () => {
      display.reset();
      live.revision++;
      transcript = {
        continuation_id: "saved",
        turns: [],
        entries: [
          {
            position: 0,
            message_kind: "response",
            parts: [
              {
                kind: "tool_call",
                tool_name: "post_to_inbox",
                tool_call_id: callId,
                value: postInput,
              },
              {
                kind: "tool_result",
                tool_name: "post_to_inbox",
                tool_call_id: callId,
                value: { ok: true },
              },
            ],
          },
        ],
      };
      query.setQueryData(["thread", "thread", "detail"], {
        continuation_id: "saved",
        thread: {
          ...thread,
          root_activity: { state: "inactive" },
          last_execution: { run_id: runId, status: "completed" },
        },
      });
    },
    close: () => {
      view.unmount();
      query.clear();
      draft.doc.destroy();
    },
  };
}

it.each(["live replay", "the terminal checkpoint"])(
  "opens an active Inbox item and flashes the exact card from %s",
  async (source) => {
    const view = renderJump({ thread_id: "thread", active_run_id: runId });
    try {
      await screen.findByText("Streaming final reply");
      expect(screen.getByLabelText("Inbox URL").textContent).toBe("Cleared");
      expect(view.PATCH).toHaveBeenCalledWith("/api/inbox/{item_id}", {
        params: { path: { item_id: "item" } },
        body: { read: true },
      });
      expect(screen.queryByText(missing)).toBeNull();
      if (source === "live replay") {
        display.blocks.set("post", {
          id: "post",
          kind: "tool",
          name: "post_to_inbox",
          toolCallId: callId,
          text: JSON.stringify(postInput),
          result: '{"ok":true}',
          done: true,
        });
        view.update();
      } else {
        view.finish();
      }
      const card = await screen.findByRole("region", { name: "Inbox post" });
      await waitFor(() => expect(card.dataset.flash).toBe(""));
      expect(document.activeElement).toBe(card);
    } finally {
      view.close();
    }
  },
);

it.each([runId, `acp-host:${runId}:0123456789abcdef`])(
  "opens live ACP post %s without looking for a tool-call card",
  async (toolCallId) => {
    const escape = vi.spyOn(CSS, "escape");
    const view = renderJump(
      { thread_id: "thread", active_run_id: runId, turn_id: runId },
      toolCallId,
    );
    try {
      await screen.findByText("Streaming final reply");
      expect(screen.getByLabelText("Inbox URL").textContent).toBe("Cleared");
      display.blocks.set("reply", {
        id: "reply",
        kind: "assistant",
        text: "More live output",
      });
      view.update();
      await screen.findByText("More live output");
      expect(escape).not.toHaveBeenCalledWith(toolCallId);
      expect(screen.queryByText(missing)).toBeNull();
    } finally {
      view.close();
    }
  },
);

it.each([
  { label: "a stateless post", location: {}, tool: "mcp_call", absent: false },
  {
    label: "a rewound post while another Run is active",
    location: { continuation_id: "initial:empty" },
    tool: "call-old",
    absent: true,
  },
])(
  "opens $label using its own location",
  async ({ location, tool, absent }) => {
    const view = renderJump({ thread_id: "thread", ...location }, tool);
    try {
      await screen.findByText("Streaming final reply");
      expect(screen.getByLabelText("Inbox URL").textContent).toBe("Cleared");
      if (absent) expect(await screen.findByText(missing)).toBeTruthy();
      else expect(screen.queryByText(missing)).toBeNull();
    } finally {
      view.close();
    }
  },
);
