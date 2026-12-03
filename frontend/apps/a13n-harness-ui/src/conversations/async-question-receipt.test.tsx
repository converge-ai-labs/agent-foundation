// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it } from "vitest";
import { MemoryRouter } from "react-router";
import type { Schema, Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import {
  AsyncQuestionReceiptCard,
  asyncQuestionReceipts,
  type AsyncQuestionReceipt,
} from "./async-question-receipt";
import { FocusDisplay, focusFrame, type DisplayBlock } from "./stream";
import { ConversationTranscript } from "./transcript";

afterEach(cleanup);

const SINGLE_RECEIPT: AsyncQuestionReceipt = {
  execution_id: "exec_async_1",
  questions: [
    {
      header: "Auth",
      question: "Which authentication flow should we use?",
      answers: [
        {
          label: "OAuth 2.0",
          description: "Standard delegated browser sign-in",
        },
      ],
    },
  ],
};

const MULTI_RECEIPT: AsyncQuestionReceipt = {
  execution_id: "exec_async_2",
  questions: [
    {
      header: "Rollout",
      question: "Which rollout pace fits best?",
      answers: [{ label: "Staged", description: "Weekly cohorts" }],
    },
    {
      header: "Metrics",
      question: "Which signals should we track?",
      answers: [
        { label: "Latency", description: "P95 response time" },
        { label: "Custom audit trail" },
      ],
    },
  ],
  response: "Start with staging before production.",
  truncated: true,
};

function renderTranscript(props: {
  entries?: Schema<"TranscriptEntry">[];
  turns?: Schema<"TranscriptTurn">[];
  blocks?: DisplayBlock[];
}) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const transport = {
    client: {
      GET: async () => ({ data: [] }),
      POST: async () => ({ data: {} }),
    },
  } as unknown as Transport;
  const wrap = (next: typeof props) => (
    <MemoryRouter>
      <QueryClientProvider client={queries}>
        <TransportContext.Provider value={transport}>
          <ConversationTranscript
            threadId="thread-1"
            entries={next.entries ?? []}
            turns={next.turns ?? []}
            blocks={next.blocks ?? []}
            localInputs={[]}
            loadDetails={false}
            running={false}
          />
        </TransportContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>
  );
  const rendered = render(wrap(props));
  return {
    ...rendered,
    rerenderWith: (next: typeof props) => rendered.rerender(wrap(next)),
  };
}

it("parses and deduplicates async question receipts from metadata", () => {
  const parsed = asyncQuestionReceipts({
    source_id: "tool_execution.completion",
    display: false,
    harness_ui: {
      question_receipts: [
        SINGLE_RECEIPT,
        { ...SINGLE_RECEIPT },
        { execution_id: "", questions: [] },
        { execution_id: "exec_empty", questions: [] },
        MULTI_RECEIPT,
      ],
    },
  });
  expect(parsed).toHaveLength(2);
  expect(parsed[0].execution_id).toBe("exec_async_1");
  expect(parsed[1].execution_id).toBe("exec_async_2");
  expect(parsed[1].truncated).toBe(true);

  expect(
    asyncQuestionReceipts({
      display: false,
      harness_ui: { question_receipts: [SINGLE_RECEIPT] },
    }),
  ).toEqual([]);
  expect(
    asyncQuestionReceipts({
      source_id: "user_input",
      display: false,
      harness_ui: { question_receipts: [SINGLE_RECEIPT] },
    }),
  ).toEqual([]);
});

it("renders a collapsed summary bubble by default and expands to show full Q&A", async () => {
  const user = userEvent.setup();
  render(<AsyncQuestionReceiptCard receipt={SINGLE_RECEIPT} />);

  const toggle = screen.getByRole("button", { name: "Answered question" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(toggle.getAttribute("aria-controls")).toBeNull();
  expect(screen.getByText("Auth")).toBeTruthy();
  expect(screen.getByText("OAuth 2.0")).toBeTruthy();
  expect(
    screen.queryByText("Which authentication flow should we use?"),
  ).toBeNull();
  expect(screen.queryByText("Standard delegated browser sign-in")).toBeNull();

  await user.click(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  const panelId = toggle.getAttribute("aria-controls");
  expect(panelId).toBeTruthy();
  expect(document.getElementById(panelId!)).toBeTruthy();
  expect(screen.getByText("Auth")).toBeTruthy();
  expect(
    screen.getByText("Which authentication flow should we use?"),
  ).toBeTruthy();
  expect(screen.getByText("OAuth 2.0")).toBeTruthy();
  expect(screen.getByText("Standard delegated browser sign-in")).toBeTruthy();

  await user.click(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(toggle.getAttribute("aria-controls")).toBeNull();
  expect(screen.getByText("OAuth 2.0")).toBeTruthy();
  expect(
    screen.queryByText("Which authentication flow should we use?"),
  ).toBeNull();
});

it("shows plural heading, collapsed decision summary, general response, and truncation notice for multi-question receipts", async () => {
  const user = userEvent.setup();
  render(<AsyncQuestionReceiptCard receipt={MULTI_RECEIPT} />);

  const toggle = screen.getByRole("button", { name: "Answered 2 questions" });
  expect(screen.getByText("Rollout")).toBeTruthy();
  expect(screen.getByText("Staged")).toBeTruthy();
  expect(screen.getByText("Metrics")).toBeTruthy();
  expect(screen.getByText("Latency, Custom audit trail")).toBeTruthy();
  expect(screen.queryByText("Weekly cohorts")).toBeNull();

  await user.click(toggle);

  expect(screen.getByText("Rollout")).toBeTruthy();
  expect(screen.getByText("Staged")).toBeTruthy();
  expect(screen.getByText("Weekly cohorts")).toBeTruthy();
  expect(screen.getByText("Metrics")).toBeTruthy();
  expect(screen.getByText("Latency")).toBeTruthy();
  expect(screen.getByText("Custom audit trail")).toBeTruthy();
  expect(screen.getByText("Response")).toBeTruthy();
  expect(
    screen.getByText("Start with staging before production."),
  ).toBeTruthy();
  expect(
    screen.getByText("Some answer text was shortened for display."),
  ).toBeTruthy();
});

function readyDisplay() {
  const display = new FocusDisplay();
  const thread = {
    thread_id: "thread-1",
    created_at: "2026-01-01",
    updated_at: "2026-01-01",
    metadata_version: 1,
    archived: false,
    configuration: {
      version: 1,
      agent_source: { kind: "agent", id: "agent-1" },
      environment_profile_id: "local",
    },
    continuation_state: "initial",
    root_activity: { state: "running", run_id: "run-1" },
  } as Schema<"ThreadSummary">;
  display.accept(
    focusFrame({
      kind: "snapshot",
      resume_cursor: "cursor-0",
      snapshot: {
        epoch: "epoch-1",
        cutover_sequence: 0,
        thread: { thread, continuation_id: null },
        root_stream: { run_id: "run-1", base_continuation_id: null },
        children: { executions: [], total: 0 },
      },
    }),
  );
  display.accept(focusFrame({ kind: "ready", resume_cursor: "cursor-0" }));
  return display;
}

it("projects async question receipts from compact display items (text_message, omitted observation) and raw custom events", () => {
  const display = readyDisplay();
  display.accept(
    focusFrame({
      kind: "event",
      resume_cursor: "cursor-1",
      event: {
        epoch: "epoch-1",
        root_thread_id: "thread-1",
        run_id: "run-1",
        run_kind: "root",
        sequence: 1,
        index: 1,
        event_type: "CUSTOM",
        payload: {
          type: "CUSTOM",
          name: "a13n.display.snapshot",
          value: {
            position: { attempt: 1, sequence: 3 },
            items: [
              {
                id: "item-idle",
                kind: "text_message",
                state: "completed",
                ordinal: 1,
                started_at: "2026-01-01T00:00:00Z",
                first_stream_id: "1-1",
                last_stream_id: "1-1",
                content: {
                  role: "user",
                  input_source: "user",
                  text: "<external_tool_completion>hidden</external_tool_completion>",
                  metadata: {
                    source_id: "tool_execution.completion",
                    display: false,
                    "a13n.steering-source": "tool_execution",
                    harness_ui: { question_receipts: [SINGLE_RECEIPT] },
                  },
                },
              },
              {
                id: "item-active-omitted",
                kind: "observation",
                state: "completed",
                ordinal: 2,
                started_at: "2026-01-01T00:00:01Z",
                first_stream_id: "1-2",
                last_stream_id: "1-2",
                content: {
                  name: "a13n.input.tool_execution",
                  value: "[Content omitted]",
                  metadata: {
                    source_id: "tool_execution.completion",
                    display: false,
                    "a13n.steering-source": "tool_execution",
                    harness_ui: { question_receipts: [MULTI_RECEIPT] },
                  },
                },
              },
              {
                id: "item-subagent",
                kind: "text_message",
                state: "completed",
                ordinal: 3,
                started_at: "2026-01-01T00:00:02Z",
                first_stream_id: "1-3",
                last_stream_id: "1-3",
                content: {
                  role: "user",
                  subagentRunId: "child-1",
                  text: "ignored",
                  metadata: {
                    source_id: "tool_execution.completion",
                    display: false,
                    harness_ui: {
                      question_receipts: [
                        { ...SINGLE_RECEIPT, execution_id: "child_exec" },
                      ],
                    },
                  },
                },
              },
            ],
          },
        },
      },
    }),
  );

  expect(
    [...display.blocks.values()].map((block) => [block.kind, block.id]),
  ).toEqual([
    ["question_receipt", "question-receipt:exec_async_1"],
    ["question_receipt", "question-receipt:exec_async_2"],
  ]);

  const rawDisplay = readyDisplay();
  rawDisplay.accept(
    focusFrame({
      kind: "event",
      resume_cursor: "cursor-2",
      event: {
        epoch: "epoch-1",
        root_thread_id: "thread-1",
        run_id: "run-1",
        run_kind: "root",
        sequence: 2,
        index: 1,
        event_type: "CUSTOM",
        payload: {
          type: "CUSTOM",
          name: "a13n.input.tool_execution",
          metadata: {
            source_id: "tool_execution.completion",
            display: false,
            "a13n.steering-source": "tool_execution",
            harness_ui: { question_receipts: [SINGLE_RECEIPT] },
          },
          value: { event: { content: "hidden" } },
        },
      },
    }),
  );
  expect([...rawDisplay.blocks.values()].map((block) => block.id)).toEqual([
    "question-receipt:exec_async_1",
  ]);
});

it("renders async question receipt inline outside execution stretches and deduplicates across live-to-saved cutover", async () => {
  const user = userEvent.setup();
  const savedEntry = {
    position: 1,
    timestamp: "2026-01-01T00:00:01Z",
    message_kind: "request",
    parts: [
      {
        kind: "user",
        text: "<external_tool_completion>hidden</external_tool_completion>",
        metadata: {
          source_id: "tool_execution.completion",
          display: false,
          "a13n.steering-source": "tool_execution",
          harness_ui: { question_receipts: [SINGLE_RECEIPT] },
        },
      },
    ],
  } as unknown as Schema<"TranscriptEntry">;
  const liveBlock: DisplayBlock = {
    id: "question-receipt:exec_async_1",
    kind: "question_receipt",
    text: "",
    done: true,
    metadata: {
      source_id: "tool_execution.completion",
      harness_ui: { question_receipts: [SINGLE_RECEIPT] },
    },
  };

  const { rerenderWith } = renderTranscript({
    entries: [
      {
        position: 0,
        timestamp: "2026-01-01T00:00:00Z",
        message_kind: "request",
        parts: [{ kind: "user", text: "Plan the auth flow" }],
      } as unknown as Schema<"TranscriptEntry">,
    ],
    turns: [
      {
        turn_id: "turn-0",
        input_position: 0,
        end_position: 1,
        preview: "Plan the auth flow",
      } as unknown as Schema<"TranscriptTurn">,
    ],
    blocks: [liveBlock],
  });

  const toggle = screen.getByRole("button", { name: "Answered question" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  await user.click(toggle);
  expect(screen.getByText("OAuth 2.0")).toBeTruthy();

  // Simulate checkpoint cutover: saved history now includes the receipt while
  // the live block is still present. Card must not duplicate and stays open.
  rerenderWith({
    entries: [
      {
        position: 0,
        timestamp: "2026-01-01T00:00:00Z",
        message_kind: "request",
        parts: [{ kind: "user", text: "Plan the auth flow" }],
      } as unknown as Schema<"TranscriptEntry">,
      savedEntry,
      {
        position: 2,
        timestamp: "2026-01-01T00:00:02Z",
        message_kind: "response",
        parts: [{ kind: "assistant", text: "Using OAuth 2.0." }],
      } as unknown as Schema<"TranscriptEntry">,
    ],
    turns: [
      {
        turn_id: "turn-0",
        input_position: 0,
        end_position: 3,
        output_position: 2,
        final_position: 2,
        preview: "Plan the auth flow",
      } as unknown as Schema<"TranscriptTurn">,
    ],
    blocks: [liveBlock],
  });

  expect(
    screen.getAllByRole("button", { name: "Answered question" }),
  ).toHaveLength(1);
  expect(
    screen.getByText("Which authentication flow should we use?"),
  ).toBeTruthy();
  expect(screen.getByText("OAuth 2.0")).toBeTruthy();
  expect(screen.getByText("Using OAuth 2.0.")).toBeTruthy();
});
