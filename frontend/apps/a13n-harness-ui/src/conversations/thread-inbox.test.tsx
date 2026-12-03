// @vitest-environment jsdom
import { useLayoutEffect, useRef } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { InboxNavigation, InboxPost, ThreadInboxContext } from "../inbox";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext } from "../transport/context";
import { scheduleRefresh } from "./refresh";
import { useThreadInbox } from "./thread-inbox";
import type { ToolView } from "./tool-presentation";

const postedAt = "2026-11-27T10:00:00Z";
const savedResult: Schema<"TranscriptEntry"> = {
  position: 2,
  message_kind: "request",
  timestamp: postedAt,
  parts: [
    { kind: "tool_result", tool_name: "post_to_inbox", tool_call_id: "call-1" },
  ],
};
const tool = {
  id: "inbox:call-1",
  toolCallId: "call-1",
  name: "post_to_inbox",
  input: { title: "Ready", message: "The draft is ready for review." },
  result: { ok: true },
};
const notBlocked = () => false;

function Transcript({
  threadId,
  atBottom,
  autoMarkRead,
  displayedTool,
  entries,
  turns,
}: {
  threadId: string;
  atBottom: boolean;
  autoMarkRead: boolean;
  displayedTool: ToolView | null;
  entries: Schema<"TranscriptEntry">[];
  turns: Schema<"TranscriptTurn">[];
}) {
  const reader = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = reader.current!;
    Object.defineProperties(element, {
      clientHeight: { value: 400 },
      scrollHeight: { value: 900 },
    });
    const rect = new DOMRect(40, 40, 680, 400);
    element.getClientRects = () => [rect] as unknown as DOMRectList;
    element.getBoundingClientRect = () => rect;
    element.scrollTop = atBottom ? 500 : 0;
  }, [atBottom]);
  const inbox = useThreadInbox({
    threadId,
    enabled: true,
    autoMarkRead,
    canRead: true,
    reader,
    blocked: notBlocked,
    savedEntries: entries,
    savedTurns: turns,
  });
  return (
    <div ref={reader} data-testid="reader">
      <ThreadInboxContext.Provider value={inbox}>
        {displayedTool && <InboxPost tool={displayedTool} />}
      </ThreadInboxContext.Provider>
    </div>
  );
}

function setup({
  threadId = "thread-example",
  atBottom = false,
  autoMarkRead = true,
  displayedTool = tool,
  shareId,
  ids = ["call-1"],
  turnIds = {},
  postContent = { kind: "result", ...tool.input },
  entries = [savedResult],
}: {
  threadId?: string;
  atBottom?: boolean;
  autoMarkRead?: boolean;
  displayedTool?: ToolView | null;
  shareId?: string;
  ids?: string[];
  turnIds?: Record<string, string>;
  postContent?: Pick<Schema<"ThreadInboxPost">, "kind" | "title" | "message">;
  entries?: Schema<"TranscriptEntry">[];
} = {}) {
  const posts = ids.map((id): Schema<"ThreadInboxPost"> => ({
    item_id: `inbox-${id}`,
    tool_call_id: id,
    has_transcript: !id.startsWith("mcp_"),
    turn_id: turnIds[id] ?? null,
    ...postContent,
    created_at: postedAt,
    read_at: null,
    done_at: null,
  }));
  const unread = (post: Schema<"ThreadInboxPost">) =>
    !post.read_at && !post.done_at;
  const mark = vi.fn();
  const patch = vi.fn();
  let patchGate: Promise<boolean> | undefined;
  let markGate: Promise<void> | undefined;
  let failNextMark = false;
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const transport = createTransport("test", vi.fn(), shareId);
  const fetch = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname;
    if (path === `/api/inbox/threads/${threadId}`) return Response.json(posts);
    if (path === `/api/inbox/threads/${threadId}/mark-read`) {
      const body = await request.json();
      mark(body);
      if (failNextMark) {
        failNextMark = false;
        return Response.json(
          { error: { message: "Try again" } },
          { status: 503 },
        );
      }
      await markGate;
      posts
        .filter((post) => unread(post) && body.item_ids.includes(post.item_id))
        .forEach((post) => {
          post.read_at = postedAt;
        });
      return new Response(null, { status: 204 });
    }
    if (request.method === "PATCH" && path.startsWith("/api/inbox/")) {
      const post = posts.find((post) => path.endsWith(`/${post.item_id}`))!;
      const body = await request.json();
      patch(body);
      if (patchGate && !(await patchGate))
        return Response.json(
          { error: { code: "test", message: "Could not update this post." } },
          { status: 500 },
        );
      if (body.done !== undefined) post.done_at = body.done ? postedAt : null;
      if (body.read !== undefined || body.done)
        post.read_at = body.read === false ? null : postedAt;
      return Response.json(post);
    }
    if (path === "/api/inbox")
      return Response.json({ unread_count: posts.filter(unread).length });
    throw new Error(`Unexpected request: ${path}`);
  });
  vi.stubGlobal("fetch", fetch);
  const tree = (
    entries: Schema<"TranscriptEntry">[],
    turns: Schema<"TranscriptTurn">[] = [],
  ) => (
    <MemoryRouter>
      <QueryClientProvider client={queries}>
        <TransportContext.Provider value={transport}>
          {!shareId && <InboxNavigation />}
          <Transcript
            threadId={threadId}
            atBottom={atBottom}
            autoMarkRead={autoMarkRead}
            displayedTool={displayedTool}
            entries={entries}
            turns={turns}
          />
        </TransportContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>
  );
  const { rerender } = render(tree(entries));
  return {
    mark,
    patch,
    fetch,
    queries,
    failMark: () => {
      failNextMark = true;
    },
    deferMark: () => {
      let finish!: () => void;
      markGate = new Promise((resolve) => {
        finish = resolve;
      });
      return finish;
    },
    deferPatch: () => {
      let finish!: (ok: boolean) => void;
      patchGate = new Promise((resolve) => {
        finish = resolve;
      });
      return finish;
    },
    selectThread: (id: string) => {
      threadId = id;
      rerender(tree(entries));
    },
    setAutoMarkRead: (enabled: boolean) => {
      autoMarkRead = enabled;
      rerender(tree(entries));
    },
    waitForPosts: () =>
      waitFor(() =>
        expect(queries.getQueryData(["inbox", "thread", threadId])).toEqual(
          posts,
        ),
      ),
    saveTranscript: (
      entries: Schema<"TranscriptEntry">[],
      turns?: Schema<"TranscriptTurn">[],
    ) => rerender(tree(entries, turns)),
    changedInInbox: async (ids: string[]) => {
      posts.forEach((post) => {
        post.read_at =
          post.tool_call_id !== null && ids.includes(post.tool_call_id)
            ? null
            : postedAt;
      });
      scheduleRefresh(queries, (query) => query.queryKey[0] === "inbox", 0);
    },
  };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("reveals the unread dot but only clears at the focused, visible bottom", async () => {
  const focus = vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const visibility = vi
    .spyOn(document, "visibilityState", "get")
    .mockReturnValue("visible");
  const { mark } = setup();
  await screen.findByRole("img", { name: "Unread" });
  expect(
    await screen.findByRole("link", { name: "Inbox, 1 unread" }),
  ).toBeTruthy();
  const reader = screen.getByTestId("reader");
  fireEvent.scroll(reader);
  expect(mark).not.toHaveBeenCalled();

  focus.mockReturnValue(false);
  reader.scrollTop = 500;
  fireEvent.scroll(reader);
  expect(mark).not.toHaveBeenCalled();

  visibility.mockReturnValue("hidden");
  focus.mockReturnValue(true);
  fireEvent.focus(window);
  expect(mark).not.toHaveBeenCalled();

  visibility.mockReturnValue("visible");
  fireEvent(document, new Event("visibilitychange"));
  fireEvent.scroll(reader);
  fireEvent.focus(window);
  await waitFor(() =>
    expect(mark).toHaveBeenCalledExactlyOnceWith({
      item_ids: ["inbox-call-1"],
    }),
  );
  await waitFor(() =>
    expect(screen.queryByRole("img", { name: "Unread" })).toBeNull(),
  );
  expect(await screen.findByRole("link", { name: "Inbox" })).toBeTruthy();
});

it("retries a failed automatic read only after a successful Inbox refetch even if posts are unchanged", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, queries, failMark } = setup();
  await screen.findByRole("img", { name: "Unread" });
  const queryKey = ["inbox", "thread", "thread-example"];
  const posts = queries.getQueryData(queryKey);
  const reader = screen.getByTestId("reader");
  failMark();
  reader.scrollTop = 500;
  fireEvent.scroll(reader);
  await waitFor(() =>
    expect(queries.getMutationCache().getAll().at(-1)?.state.status).toBe(
      "error",
    ),
  );
  fireEvent.scroll(reader);
  fireEvent.focus(window);
  expect(mark).toHaveBeenCalledTimes(1);
  await act(async () => {
    await queries.refetchQueries({ queryKey });
    expect(queries.getQueryData(queryKey)).toBe(posts);
  });
  await screen.findByRole("button", { name: "Mark as unread" });
  expect(mark).toHaveBeenCalledTimes(2);
});

it("updates an open historical card after Inbox invalidation without clearing an explicit unread mark", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, changedInInbox } = setup();
  await screen.findByRole("img", { name: "Unread" });
  await act(() => changedInInbox([]));
  await waitFor(() =>
    expect(screen.queryByRole("img", { name: "Unread" })).toBeNull(),
  );
  await act(() => changedInInbox(["call-1"]));
  await screen.findByRole("img", { name: "Unread" });
  fireEvent.scroll(screen.getByTestId("reader"));
  expect(mark).not.toHaveBeenCalled();
});

it("keeps a live post unread until its saved result reaches the transcript", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, saveTranscript } = setup({
    atBottom: true,
    entries: [
      {
        position: 1,
        message_kind: "response",
        timestamp: "2026-11-27T09:59:00Z",
        parts: [],
      },
    ],
  });
  await screen.findByRole("img", { name: "Unread" });
  fireEvent.scroll(screen.getByTestId("reader"));
  expect(mark).not.toHaveBeenCalled();
  saveTranscript([savedResult]);
  await waitFor(() =>
    expect(mark).toHaveBeenCalledExactlyOnceWith({
      item_ids: ["inbox-call-1"],
    }),
  );
});

it("reads fallback-only ACP posts once their turn is saved, without later assistant text", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const callId = "acp-host:run-current:abc123";
  const { mark, waitForPosts, saveTranscript } = setup({
    atBottom: true,
    displayedTool: null,
    ids: [callId, "run-legacy"],
    turnIds: { [callId]: "run-current" },
    entries: [],
  });
  await waitForPosts();
  fireEvent.scroll(screen.getByTestId("reader"));
  expect(mark).not.toHaveBeenCalled();

  const entries: Schema<"TranscriptEntry">[] = [
    {
      position: 0,
      message_kind: "request",
      timestamp: "2026-11-27T09:58:00Z",
      parts: [],
    },
    {
      position: 1,
      message_kind: "request",
      timestamp: "2026-11-27T09:59:00Z",
      parts: [],
    },
  ];
  saveTranscript(entries, [
    {
      turn_id: "run-legacy",
      input_position: 0,
      end_position: 1,
      preview: "Earlier prompt",
    },
    {
      turn_id: "run-current",
      input_position: 1,
      end_position: 2,
      preview: "Current prompt",
    },
  ]);
  await waitFor(() =>
    expect(mark).toHaveBeenCalledExactlyOnceWith({
      item_ids: [`inbox-${callId}`, "inbox-run-legacy"],
    }),
  );
});

it("renders saved ACP Inbox content when the peer does not provide tool arguments", async () => {
  setup({
    displayedTool: { ...tool, input: undefined },
    postContent: {
      kind: "milestone",
      title: "Review checkpoint",
      message: "The review found **three actionable fixes**.",
    },
  });
  expect(await screen.findByText("Review checkpoint")).toBeTruthy();
  expect(screen.getByText("Milestone")).toBeTruthy();
  expect(screen.getByText("three actionable fixes").tagName).toBe("STRONG");
});

it("preserves transcript arguments when an Inbox record has a reused peer call ID", async () => {
  setup({
    displayedTool: { ...tool, input: { ...tool.input, kind: "result" } },
    postContent: {
      kind: "milestone",
      title: "Earlier post",
      message: "Earlier body",
    },
  });
  await screen.findByRole("button", { name: "Mark as read" });
  expect(screen.getByText("Result")).toBeTruthy();
  expect(screen.getByText("Ready")).toBeTruthy();
  expect(screen.getByText("The draft is ready for review.")).toBeTruthy();
  expect(screen.queryByText("Earlier post")).toBeNull();
});

it("clears Bot items even when a post has no transcript card", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark } = setup({
    threadId: "thread_bot",
    atBottom: true,
    ids: ["mcp_without_transcript", "call-1"],
    entries: [],
  });
  await waitFor(() =>
    expect(mark).toHaveBeenCalledExactlyOnceWith({
      item_ids: ["inbox-mcp_without_transcript"],
    }),
  );
});

it("keeps the shared transcript card as text without querying or opening Inbox", () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { fetch } = setup({ shareId: "shared", atBottom: true });
  expect(screen.getByText("Sent to Inbox")).toBeTruthy();
  expect(screen.getByText("Ready")).toBeTruthy();
  expect(screen.getByText("The draft is ready for review.")).toBeTruthy();
  expect(screen.queryByText("Review checkpoint")).toBeNull();
  expect(screen.queryByRole("link", { name: "Sent to Inbox" })).toBeNull();
  expect(screen.queryByRole("img", { name: "Unread" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Mark as/ })).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
});

it("uses the live setting to stop and resume automatic read without hiding card actions", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, setAutoMarkRead } = setup({
    atBottom: true,
    autoMarkRead: false,
  });
  await screen.findByRole("button", { name: "Mark as read" });
  fireEvent.scroll(screen.getByTestId("reader"));
  expect(mark).not.toHaveBeenCalled();
  setAutoMarkRead(true);
  await screen.findByRole("button", { name: "Mark as unread" });
  expect(mark).toHaveBeenCalledExactlyOnceWith({ item_ids: ["inbox-call-1"] });
});

it("keeps a card manually marked unread at the focused bottom of the chat", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, patch } = setup({ atBottom: true });
  fireEvent.click(
    await screen.findByRole("button", { name: "Mark as unread" }),
  );
  await screen.findByRole("img", { name: "Unread" });
  const reader = screen.getByTestId("reader");
  fireEvent.scroll(reader);
  fireEvent.focus(window);
  expect(
    await screen.findByRole("link", { name: "Inbox, 1 unread" }),
  ).toBeTruthy();
  expect(mark).toHaveBeenCalledTimes(1);
  expect(patch).toHaveBeenCalledExactlyOnceWith({ read: false });
});

it.each(["Mark as read", "Mark as done"])(
  "clears the visibility fence after %s succeeds",
  async (action) => {
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    const { mark, changedInInbox } = setup({ atBottom: true });
    fireEvent.click(
      await screen.findByRole("button", { name: "Mark as unread" }),
    );
    fireEvent.click(await screen.findByRole("button", { name: action }));
    if (action === "Mark as done") {
      fireEvent.click(
        await screen.findByRole("button", { name: "Move back to Open" }),
      );
    }
    await screen.findByRole("button", { name: "Mark as unread" });
    // A later Inbox action can mark the item unread again independently.
    await act(() => changedInInbox(["call-1"]));
    await waitFor(() => expect(mark).toHaveBeenCalledTimes(2));
  },
);

it("clears the visibility fence when a mounted view switches threads", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, selectThread } = setup({ atBottom: true });
  fireEvent.click(
    await screen.findByRole("button", { name: "Mark as unread" }),
  );
  await screen.findByRole("button", { name: "Mark as read" });
  selectThread("thread-other");
  selectThread("thread-example");
  await waitFor(() => expect(mark).toHaveBeenCalledTimes(2));
});

it("lets a manual unread write win over an already submitted automatic batch", async () => {
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const { mark, patch, deferMark } = setup();
  const finishMark = deferMark();
  const read = await screen.findByRole("button", { name: "Mark as read" });
  const reader = screen.getByTestId("reader");
  reader.scrollTop = 500;
  fireEvent.scroll(reader);
  await waitFor(() => expect(mark).toHaveBeenCalledTimes(1));
  fireEvent.click(read);
  const manualUnread = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Mark as unread",
  });
  fireEvent.click(manualUnread);
  await waitFor(() => expect(manualUnread.disabled).toBe(true));
  expect(patch).toHaveBeenCalledExactlyOnceWith({ read: true });
  await act(() => finishMark());
  await screen.findByRole("button", { name: "Mark as read" });
  expect(patch.mock.calls).toEqual([[{ read: true }], [{ read: false }]]);
  expect(mark).toHaveBeenCalledTimes(1);
});

it("reads, completes, and reopens a card without navigating or changing its message", async () => {
  const { patch } = setup({ autoMarkRead: false });
  fireEvent.click(await screen.findByRole("button", { name: "Mark as read" }));
  await screen.findByRole("button", { name: "Mark as unread" });
  fireEvent.click(screen.getByRole("button", { name: "Mark as done" }));
  const reopen = await screen.findByRole("button", {
    name: "Move back to Open",
  });
  expect(screen.getByText("Done")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: /Mark as (un)?read/ }),
  ).toBeNull();
  fireEvent.click(reopen);
  await screen.findByRole("button", { name: "Mark as done" });
  expect(screen.getByRole("button", { name: "Mark as unread" })).toBeTruthy();
  expect(screen.getByText("The draft is ready for review.")).toBeTruthy();
  expect(patch.mock.calls).toEqual([
    [{ read: true }],
    [{ done: true }],
    [{ done: false }],
  ]);
});

it("disables both actions in flight and reports a mutation failure inline", async () => {
  const { deferPatch } = setup();
  const finish = deferPatch();
  const read = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Mark as read",
  });
  const done = screen.getByRole<HTMLButtonElement>("button", {
    name: "Mark as done",
  });
  fireEvent.click(done);
  await waitFor(() => expect(read.disabled && done.disabled).toBe(true));
  await act(() => finish(false));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Could not update this post.",
  );
  expect(read.disabled || done.disabled).toBe(false);
  expect(screen.getByRole("img", { name: "Unread" })).toBeTruthy();
});

it.each([false, true])(
  "omits controls for a post without a successful receipt (stopped=%s)",
  async (stopped) => {
    const displayedTool = { ...tool, result: undefined, stopped };
    setup({ displayedTool });
    await screen.findByRole("link", { name: "Inbox, 1 unread" });
    expect(
      screen.getByText(stopped ? "Not sent to Inbox" : "Sending to Inbox…"),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Mark as/ })).toBeNull();
  },
);
