// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AppCard } from "../app-plugins/contract";
import { GuestAccessContext, TransportContext } from "../transport/context";
import { createTransport, type Schema } from "../transport/client";
import { projectDisplay } from "./display-projection";
import { displayItem } from "./test-display-fixture";
import { OpenHostFile } from "./tool-call";
import { savedTools } from "./tool-presentation";
import { ConversationTranscript } from "./transcript";

vi.mock("../app-plugins/slots", () => ({
  AppCardSlot: ({ card }: { card: AppCard }) => (
    <p>
      {card.app_id}: {String(card.payload)}
    </p>
  ),
}));

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const turn = {
  turn_id: "one",
  input_ordinal: 1,
  end_ordinal: 3,
  output_ordinal: 2,
  final_ordinal: 2,
  preview: "Question",
};
function project(
  items: Schema<"Item">[],
  turns: Schema<"DisplayTurn">[] = [],
  continuation = "checkpoint-one",
) {
  return projectDisplay(
    {
      continuation_id: continuation,
      completion_version: 1,
      position: { attempt: 1, sequence: 5 },
      items,
      turns,
    },
    "chat",
  );
}

function transcript(page: Schema<"TranscriptPage">, guest = false) {
  return (
    <GuestAccessContext value={guest ? ({} as Schema<"ShareAccess">) : null}>
      <ConversationTranscript
        threadId="chat"
        blocks={[]}
        localInputs={[]}
        entries={page.entries}
        turns={page.turns ?? []}
      />
    </GuestAccessContext>
  );
}

it("auto-loads externalized assistant replies while keeping long user inputs on demand", async () => {
  const input = "Question " + "input ".repeat(3500) + "end of user input";
  const reply = "Answer " + "output ".repeat(3500) + "end of assistant reply";
  const raw = [
    { id: "input", role: "user", full: input, preview: "Question preview" },
    { id: "reply", role: "assistant", full: reply, preview: "Answer preview" },
  ];
  const items: Schema<"Item">[] = raw.map(
    ({ id, role, full, preview }, index) => ({
      ...displayItem(id, index + 1, "text_message", { text: preview, role }),
      content_refs: {
        text: {
          id: `ref-${id}`,
          media_type: "text/plain",
          size_bytes: full.length,
          preview,
        },
      },
    }),
  );
  const reads: URL[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) => {
      const url = new URL(request.url);
      reads.push(url);
      const item = raw.find(({ id }) =>
        url.pathname.endsWith(`/items/${id}/content/text`),
      );
      return Promise.resolve(
        item
          ? Response.json({
              id: `ref-${item.id}`,
              value: item.full,
              truncated: false,
            })
          : Response.json({}, { status: 404 }),
      );
    }),
  );
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const queries = new QueryClient();
  const transport = createTransport("owner-key", () => {});
  const renderAt = (source: string) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        {transcript(project(items, [turn], source))}
      </TransportContext>
    </QueryClientProvider>
  );
  const view = render(renderAt("checkpoint-one"));
  const inputRow = within(
    screen
      .getByText("Question preview")
      .closest("[data-reading-anchor]") as HTMLElement,
  );
  const replyRow = within(
    (await screen.findByText(/end of assistant reply/)).closest(
      "[data-reading-anchor]",
    ) as HTMLElement,
  );
  expect(
    replyRow.queryByRole("button", { name: "Show full message" }),
  ).toBeNull();
  expect(replyRow.queryByRole("button", { name: "Show less" })).toBeNull();
  expect(reads.map((url) => url.pathname)).toEqual([
    "/api/threads/chat/display/items/reply/content/text",
  ]);
  fireEvent.click(replyRow.getByRole("button", { name: "Copy message" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(reply.trim()));
  fireEvent.click(inputRow.getByRole("button", { name: "Show full message" }));
  await inputRow.findByText(/end of user input/);
  fireEvent.click(inputRow.getByRole("button", { name: "Copy message" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(input));
  expect(
    reads.map((url) => [url.pathname, Object.fromEntries(url.searchParams)]),
  ).toEqual([
    [
      "/api/threads/chat/display/items/reply/content/text",
      { continuation_id: "checkpoint-one", ordinal: "2", ref_id: "ref-reply" },
    ],
    [
      "/api/threads/chat/display/items/input/content/text",
      { continuation_id: "checkpoint-one", ordinal: "1", ref_id: "ref-input" },
    ],
  ]);
  view.rerender(renderAt("checkpoint-two"));
  expect(replyRow.getByText(/end of assistant reply/)).toBeTruthy();
  expect(screen.queryByText("Loading message…")).toBeNull();
  expect(reads).toHaveLength(2);
});

it("renders a saved question receipt for an owner, but never renders it in a guest transcript", () => {
  const saved = displayItem("receipt", 1, "observation", {
    type: "QUESTION_RECEIPT",
    metadata: {
      display: false,
      source_id: "tool_execution.completion",
      harness_ui: {
        question_receipts: [
          { execution_id: "exec_a", response: "Keep the form" },
        ],
      },
    },
  });
  const hidden = displayItem("hidden", 2, "text_message", {
    role: "user",
    text: "Internal completion",
    metadata: { display: false },
  });
  const owner = render(transcript(project([saved, hidden])));
  expect(screen.getByText("Keep the form")).toBeTruthy();
  expect(screen.queryByText("Internal completion")).toBeNull();
  owner.rerender(transcript(project([saved, hidden]), true));
  expect(screen.queryByText("Keep the form")).toBeNull();
  owner.rerender(
    transcript(project([{ ...saved, content: { redacted: true } }]), true),
  );
  expect(screen.queryByText("Keep the form")).toBeNull();
});

it("restores independent App plugin cards from event envelopes and the legacy card field", () => {
  const card = (digit: string, payload: string) => ({
    id: `appcard_${digit.repeat(32)}`,
    app_id: `example-${digit}`,
    schema_version: 1,
    kind: "status",
    anchor: { thread_id: "chat", run_id: "run-one" },
    payload,
  });
  const items = [
    displayItem("card-1", 1, "observation", {
      name: "a13n.app.card",
      value: { event: { card: card("1", "First saved card") } },
    }),
    displayItem("card-2", 2, "observation", {
      name: "a13n.app.card",
      value: { event: { card: card("2", "Second saved card") } },
    }),
    displayItem("card-3", 3, "observation", {
      app_card: card("3", "Legacy saved card"),
    }),
    displayItem("invalid", 4, "observation", {
      name: "a13n.app.card",
      value: { event: { card: { payload: "Unadmitted card" } } },
    }),
  ];
  render(transcript(project(items)));
  expect(screen.getByText("example-1: First saved card")).toBeTruthy();
  expect(screen.getByText("example-2: Second saved card")).toBeTruthy();
  expect(screen.getByText("example-3: Legacy saved card")).toBeTruthy();
  expect(screen.queryByText(/Unadmitted card/)).toBeNull();
});

it("retains CodeAct calls when joining a saved display item with its result", () => {
  const codeact = {
    execution_id: "exec",
    kind: "program",
    status: "completed",
    call_count: 1,
    calls: [
      {
        ordinal: 1,
        tool: "browser_act",
        outcome: "completed",
        duration_ms: 42,
      },
    ],
  };
  const page = project([
    displayItem("code", 1, "tool_call", {
      toolCallName: "run_program",
      toolCallId: "outer",
      arguments: { path: "demo.codeact.py" },
      result: "ok",
      codeact,
    }),
  ]);
  expect(savedTools(page.entries).get(page.entries[0].parts[0])).toMatchObject({
    name: "run_program",
    result: "ok",
    codeact,
  });
});

it("keeps compact Subagent arguments and result together in one tool without a native call ID", () => {
  const page = project([
    displayItem("compact", 1, "tool_call", {
      toolCallName: "check",
      arguments: { target: "a" },
      result: "passed",
    }),
  ]);
  expect([...savedTools(page.entries).values()].filter(Boolean)).toEqual([
    expect.objectContaining({
      id: "compact",
      name: "check",
      input: { target: "a" },
      result: "passed",
    }),
  ]);
});

function withSavedField(item: Schema<"Item">, field: string, value: unknown) {
  return {
    ...item,
    content_refs: {
      [field]: {
        id: `ref-${item.id}`,
        size_bytes: new TextEncoder().encode(JSON.stringify(value)).length,
        media_type:
          typeof value === "string" ? "text/plain" : "application/json",
        preview: "",
      },
    },
  } satisfies Schema<"Item">;
}

function renderSaved(items: Schema<"Item">[], fields: Record<string, unknown>) {
  const reads: URL[] = [];
  vi.stubGlobal("fetch", (request: Request) => {
    const url = new URL(request.url);
    reads.push(url);
    const key = url.pathname.split("/items/")[1];
    return Promise.resolve(
      key in fields
        ? Response.json({ value: fields[key], truncated: false })
        : Response.json({}, { status: 404 }),
    );
  });
  const client = new QueryClient();
  const openFile = vi.fn();
  const view = render(
    <QueryClientProvider client={client}>
      <TransportContext value={createTransport("owner-key", () => {})}>
        <OpenHostFile value={openFile}>
          {transcript(project(items))}
        </OpenHostFile>
      </TransportContext>
    </QueryClientProvider>,
  );
  return { ...view, reads, openFile };
}

it("renders ACP tool headers immediately and loads peer diffs and terminal output only on expand", async () => {
  const header = {
    title: "Rewrite example",
    kind: "edit",
    status: "completed",
    parentToolUseId: "parent-call",
    locations: [{ path: "src/example.py", line: 1 }],
  };
  const full = {
    ...header,
    content: [
      {
        type: "diff",
        path: "src/example.py",
        oldText: null,
        newText: "# " + "example ".repeat(2200) + "end of peer diff",
      },
    ],
    terminalPreview: { text: "Peer process finished" },
    rawInput: { name: "src/example.py" },
    rawOutput: { edits: 1 },
  };
  const { reads, container } = renderSaved(
    [
      displayItem("parent", 1, "tool_call", {
        toolCallId: "parent-call",
        toolCallName: "parent",
        arguments: {},
      }),
      withSavedField(
        displayItem("edit", 2, "tool_call", {
          toolCallId: "peer-call",
          toolCallName: "peer_edit",
          arguments: {},
          acp: header,
        }),
        "acp",
        full,
      ),
    ],
    { "edit/content/acp": full },
  );

  const tool = within(
    container.querySelector('[data-tool-id="edit"]') as HTMLElement,
  );
  const trigger = tool.getByRole("button", {
    name: /File changes.*src\/example\.py/,
  });
  expect(tool.queryByText("Peer process finished")).toBeNull();
  expect(reads).toHaveLength(0);
  fireEvent.click(trigger);
  await tool.findByText("Peer process finished");
  expect(tool.getByText(/end of peer diff/)).toBeTruthy();
  expect(
    reads.map((url) => [url.pathname, url.searchParams.get("ref_id")]),
  ).toEqual([["/api/threads/chat/display/items/edit/content/acp", "ref-edit"]]);
});

it("keeps preview peer sessions reachable without treating hydrated peer locations as Host evidence", async () => {
  const session = { type: "session", sessionId: "peer" };
  const header = {
    title: "Inspect checkout",
    kind: "read",
    content: [session],
    locations: [{ path: "/project/src/checkout.ts", line: 1 }],
  };
  const full = {
    ...header,
    locations: [
      ...header.locations,
      { path: "/project/src/retry.ts", line: 48 },
    ],
    terminalPreview: { text: "Checkout history available" },
    rawOutput: "Checkout history ".repeat(1200),
  };
  const { reads, container, openFile } = renderSaved(
    [
      withSavedField(
        displayItem("peer-tool", 1, "tool_call", {
          toolCallId: "peer-call",
          toolCallName: "read_file",
          acp: header,
        }),
        "acp",
        full,
      ),
    ],
    { "peer-tool/content/acp": full },
  );
  const card = container.querySelector<HTMLDetailsElement>(
    "[data-acp-session-id='peer']",
  )!;
  expect(card.open).toBe(false);
  card.scrollIntoView = vi.fn();
  expect(reads).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: /src\/checkout\.ts/ }));
  await screen.findByText("Checkout history available");
  expect(
    screen.queryByRole("button", { name: "/project/src/retry.ts:48" }),
  ).toBeNull();
  expect(openFile).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "View peer session" }));
  expect(card.open).toBe(true);
  expect(card.scrollIntoView).toHaveBeenCalledOnce();
  expect(reads.map((url) => url.pathname)).toEqual([
    "/api/threads/chat/display/items/peer-tool/content/acp",
  ]);
});

it("infers an ACP edit from hydrated arguments even with an inline ACP header", async () => {
  const args = {
    Path: "src/checkout.ts",
    Target: "const retryId = newId();",
    Replacement:
      "// " + "notes ".repeat(3000) + "\nconst retryId = originalId;",
  };
  const { reads } = renderSaved(
    [
      withSavedField(
        displayItem("edit", 1, "tool_call", {
          toolCallId: "edit",
          toolCallName: "edit_file",
          arguments: "partial JSON",
          acp: {
            title: "Preserve retry ID",
            kind: "edit",
            status: "completed",
            locations: [{ path: "src/checkout.ts", line: 1 }],
          },
        }),
        "arguments",
        args,
      ),
    ],
    { "edit/content/arguments": args },
  );
  expect(reads).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: /src\/checkout\.ts/ }));
  expect(
    await screen.findByRole("region", { name: "Applied edit" }),
  ).toBeTruthy();
  expect(reads.map((url) => url.pathname)).toEqual([
    "/api/threads/chat/display/items/edit/content/arguments",
  ]);
});

it("loads a failed compaction diagnostic even when no summary exists", async () => {
  const preview = {
    compactionId: "compact",
    status: "failed",
    error: "Failure preview",
  };
  const full = {
    ...preview,
    error: "Peer error: " + "detail ".repeat(3000) + "end of diagnostic",
  };
  const { reads } = renderSaved(
    [
      withSavedField(
        displayItem("compaction", 1, "observation", {
          name: "a13n.acp.compaction",
          value: preview,
        }),
        "value",
        full,
      ),
    ],
    { "compaction/content/value": full },
  );
  expect(screen.getByText("Failed")).toBeTruthy();
  const details = screen.getByText("Compact Summary").closest("details")!;
  expect(reads).toHaveLength(0);
  await userEvent.click(within(details).getByText("Compact Summary"));
  await within(details).findByText(/end of diagnostic/);
  expect(
    within(details).queryByRole("button", { name: "Show full message" }),
  ).toBeNull();
  expect(screen.queryByText("Could not load the full message.")).toBeNull();
});

it("previews checklist entries and restores the complete ordered ACP plan", async () => {
  const first = {
    content: "Check the stored purchase identifier",
    status: "completed",
  };
  const preview = { type: "items", planId: "retry-check", entries: [first] };
  const full = {
    ...preview,
    entries: [
      first,
      {
        content: "Read the source " + "notes ".repeat(3000) + "and retry",
        status: "pending",
      },
      { content: "Verify the final charge", status: "in_progress" },
    ],
  };
  const { reads } = renderSaved(
    [
      withSavedField(
        displayItem("plan", 1, "observation", {
          name: "a13n.acp.plan",
          value: preview,
        }),
        "value",
        full,
      ),
    ],
    { "plan/content/value": full },
  );
  expect(screen.getAllByRole("listitem")).toHaveLength(1);
  expect(screen.getByText(first.content)).toBeTruthy();
  expect(reads).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Show full message" }));
  await screen.findByText("Verify the final charge");
  expect(
    screen.getAllByRole("listitem").map((item) => item.textContent),
  ).toEqual(full.entries.map((entry) => entry.content));
});

it.each([
  [
    "a13n.acp.plan",
    { type: "markdown", planId: "report" },
    "content",
    "Agent plan",
  ],
  [
    "a13n.acp.compaction",
    { compactionId: "compact", status: "completed" },
    "summary",
    "Compact Summary",
  ],
  [
    "a13n.acp.session_message",
    { messageId: "child-answer", role: "assistant" },
    "text",
    null,
  ],
  ["a13n.acp.notice", { title: "Peer notice" }, "description", null],
  [
    "a13n.context.compaction_summary",
    { operation_id: "compact" },
    "summary",
    "Compact Summary",
  ],
  [
    "a13n.context.handoff_summary",
    { operation_id: "handoff" },
    "summary",
    "Summary",
  ],
])(
  "hydrates the saved %s without losing its preview",
  async (name, fields, body, heading) => {
    const value = (text: string) => {
      const payload = { ...fields, [body]: text };
      return name.startsWith("a13n.context.") ? { event: payload } : payload;
    };
    const full = value(
      "Saved preview " + "body ".repeat(3500) + "final retained line",
    );
    const { reads } = renderSaved(
      [
        withSavedField(
          displayItem("observation", 1, "observation", {
            name,
            value: value("Saved preview"),
          }),
          "value",
          full,
        ),
      ],
      { "observation/content/value": full },
    );

    if (heading) expect(screen.getByText(heading)).toBeTruthy();
    expect(screen.getAllByText("Saved preview").length).toBeGreaterThan(0);
    expect(screen.queryByText(/final retained line/)).toBeNull();
    expect(reads).toHaveLength(0);
    if (
      name === "a13n.acp.compaction" ||
      name === "a13n.context.compaction_summary" ||
      name === "a13n.context.handoff_summary"
    ) {
      await userEvent.click(screen.getByText(heading!));
      expect(
        screen.queryByRole("button", { name: "Show full message" }),
      ).toBeNull();
    } else {
      fireEvent.click(
        screen.getByRole("button", { name: "Show full message" }),
      );
    }
    await screen.findByText(/final retained line/);
    expect(reads.map((url) => url.pathname)).toEqual([
      "/api/threads/chat/display/items/observation/content/value",
    ]);
  },
);

it("keeps the saved child thought separate from the child reply and hydrates both in the peer session", async () => {
  const scopedId = "scope_0123456789abcdef0123456789abcdef";
  const suffix = " nested text".repeat(1600);
  const thought = suffix + " end of child reasoning";
  const reply = suffix + " end of child reply";
  const { container, reads } = renderSaved(
    [
      withSavedField(
        displayItem("thought", 1, "reasoning_message", {
          acpSessionId: scopedId,
          text: "Child thought preview",
        }),
        "text",
        thought,
      ),
      withSavedField(
        displayItem("reply", 2, "text_message", {
          acpSessionId: scopedId,
          role: "assistant",
          text: "Child reply preview",
        }),
        "text",
        reply,
      ),
      displayItem("subagent", 3, "text_message", {
        subagentRunId: scopedId,
        role: "assistant",
        text: "Native child output must not become root prose",
      }),
      displayItem("root", 4, "text_message", {
        role: "assistant",
        text: "Root reply",
      }),
    ],
    { "thought/content/text": thought, "reply/content/text": reply },
  );

  const card = container.querySelector<HTMLDetailsElement>(
    `[data-acp-session-id='${scopedId}']`,
  )!;
  const peer = within(card);
  expect(reads).toHaveLength(0);
  await userEvent.click(peer.getByText("Peer session"));
  await peer.findByText(/end of child reply/);
  expect(peer.queryByRole("button", { name: "Show full message" })).toBeNull();
  expect(peer.queryByText("Root reply")).toBeNull();
  expect(
    screen.queryByText("Native child output must not become root prose"),
  ).toBeNull();
  expect(peer.queryByRole("button", { name: "Copy message" })).toBeNull();
  expect(reads.map((url) => url.pathname)).toEqual([
    "/api/threads/chat/display/items/reply/content/text",
  ]);
  await userEvent.click(peer.getByText("Thought"));
  const thoughtRegion = within(
    await peer.findByRole("region", { name: "Thought content" }),
  );
  await thoughtRegion.findByText(/end of child reasoning/);
  expect(thoughtRegion.queryByText("Child reply preview")).toBeNull();
  expect(reads.map((url) => url.pathname)).toEqual([
    "/api/threads/chat/display/items/reply/content/text",
    "/api/threads/chat/display/items/thought/content/text",
  ]);
});

it("only opens paths with independent Host evidence, even when aliases share the same path", () => {
  const path = "/project/src/index.ts";
  const { openFile } = renderSaved(
    ["workspace", "remote", undefined].map((alias, index) =>
      displayItem(`view-${index}`, index + 1, "tool_call", {
        toolCallId: `call-${index}`,
        toolCallName: "view",
        arguments: { alias, file_path: path },
        value: {
          alias,
          file_path: path,
          ok: true,
          host_locations: [{ alias, path }],
        },
        host_locations:
          alias === "workspace" ? [{ alias, path, line: 42 }] : undefined,
      }),
    ),
    {},
  );
  fireEvent.click(screen.getByRole("button", { name: /Explored/ }));
  fireEvent.click(screen.getByRole("button", { name: `${path}:42` }));
  expect(openFile).toHaveBeenCalledWith(path, 42);
  expect(screen.queryByRole("button", { name: "Open on host" })).toBeNull();
});
