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
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AppCard } from "../app-plugins/contract";
import { GuestAccessContext, TransportContext } from "../transport/context";
import { createTransport, type Schema } from "../transport/client";
import { projectDisplay } from "./display-projection";
import { displayItem } from "./test-display-fixture";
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
function project(items: Schema<"Item">[], turns: Schema<"DisplayTurn">[] = []) {
  return projectDisplay(
    {
      continuation_id: "checkpoint-one",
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

it("reads and copies complete long user and assistant messages only on demand from loaded items", async () => {
  const input = "Question " + "input ".repeat(3500) + "end of user input";
  const reply = "Answer " + "output ".repeat(3500) + "end of assistant reply";
  const raw = [
    { id: "input", role: "user", full: input, preview: "Question preview" },
    { id: "reply", role: "assistant", full: reply, preview: "Answer preview" },
  ];
  const page = project(
    raw.map(({ id, role, full, preview }, index) => ({
      ...displayItem(id, index + 1, "text_message", { text: preview, role }),
      content_refs: {
        text: {
          id: `ref-${id}`,
          media_type: "text/plain",
          size_bytes: full.length,
          preview,
        },
      },
    })),
    [turn],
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
          ? Response.json({ value: item.full, truncated: false })
          : Response.json({}, { status: 404 }),
      );
    }),
  );
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const queries = new QueryClient();
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={createTransport("owner-key", () => {})}>
        {transcript(page)}
      </TransportContext>
    </QueryClientProvider>,
  );
  const inputRow = within(
    screen
      .getByText("Question preview")
      .closest("[data-reading-anchor]") as HTMLElement,
  );
  const replyRow = within(
    screen
      .getByText("Answer preview")
      .closest("[data-reading-anchor]") as HTMLElement,
  );
  expect(reads).toHaveLength(0);
  fireEvent.click(replyRow.getByRole("button", { name: "Copy message" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(reply.trim()));
  fireEvent.click(replyRow.getByRole("button", { name: "Show full message" }));
  await replyRow.findByText(/end of assistant reply/);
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
