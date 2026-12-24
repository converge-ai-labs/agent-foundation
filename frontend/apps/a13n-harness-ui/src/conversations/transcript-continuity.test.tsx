import { projectDisplay } from "./display-projection";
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
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import type { DisplayBlock } from "./stream";
import { ConversationTranscript } from "./transcript";
import { MessageBranches } from "./message-branch";
import { rewindHistory, transcriptHistory, useHistory } from "./queries";
import { previewInput, type LocalInput } from "./local-input";

beforeEach(() =>
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })),
);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
// WebUI submissions carry canonical `input_` + 32 hex source IDs.
const submission = `input_${"1".repeat(32)}`;
const local: LocalInput = {
  id: submission,
  action: "send",
  state: "accepted",
  parts: previewInput(submission, ["Prompt"]),
};
const input: Schema<"TranscriptEntry"> = {
  position: 0,
  message_kind: "request",
  parts: local.parts as Schema<"TranscriptPart">[],
};
const output: Schema<"TranscriptEntry"> = {
  position: 1,
  message_kind: "response",
  parts: [{ kind: "assistant", text: "Visible reply" }],
};
const turn = {
  turn_id: "round",
  input_position: 0,
  end_position: 1,
  preview: "Prompt",
};
const props = {
  entries: [input],
  turns: [turn],
  localInputs: [],
  threadId: "one",
  continuation: "C0",
};
const readingAnchor = (node: HTMLElement) =>
  node.closest<HTMLElement>("[data-reading-anchor]")?.dataset.readingAnchor;

it("keeps the visible answer mounted when a partial turn gains its input", () => {
  const turns = [{ ...turn, end_position: 2 }];
  const view = render(
    <ConversationTranscript
      {...props}
      blocks={[]}
      turns={turns}
      entries={[output]}
    />,
  );
  const answer = screen.getByText("Visible reply");
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={[]}
      turns={turns}
      entries={[input, output]}
    />,
  );
  expect(screen.getByText("Prompt")).toBeTruthy();
  expect(screen.getByText("Visible reply")).toBe(answer);
});

it("shows only the successful Inbox retry as a card in live output", () => {
  const args = {
    kind: "result",
    title: "Review complete",
    message: "The review is ready.",
  };
  const error = 'unknown tool: "post_to_inbox" — check spelling';
  const attempts = [
    {
      id: "call-failed",
      acp: { title: "Run post_to_inbox", status: "failed" },
      outcome: "failed",
      result: error,
    },
    {
      id: "call-posted",
      acp: {
        title: "Run mcp_harness-host_post_to_inbox",
        status: "completed",
      },
      outcome: "success",
      result: '{"ok":true,"item_id":"inbox-review"}',
    },
  ] as const;
  const blocks: DisplayBlock[] = attempts.map(({ id, ...attempt }) => ({
    id,
    kind: "tool",
    name: "post_to_inbox",
    toolCallId: id,
    text: JSON.stringify(args),
    done: true,
    ...attempt,
  }));
  render(
    <MemoryRouter>
      <ConversationTranscript
        {...props}
        entries={[input]}
        turns={[{ ...turn, end_position: 1 }]}
        blocks={blocks}
        running
      />
    </MemoryRouter>,
  );

  const cards = screen.getAllByRole("region", { name: "Inbox post" });
  expect(cards).toHaveLength(1);
  expect(cards[0].dataset.inboxCall).toBe("call-posted");
  expect(screen.getByText("Sent to Inbox")).toBeTruthy();
  expect(screen.queryByText(error)).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  fireEvent.click(screen.getByRole("button", { name: /post_to_inbox/ }));
  expect(screen.getByText(error)).toBeTruthy();
});

it("branches from an imported reply without a timestamp", () => {
  const create = vi.fn();
  const imported = {
    ...turn,
    turn_id: "entry:0",
    timestamp: null,
    end_position: 2,
    output_position: 1,
  };
  render(
    <MessageBranches
      value={{
        active: false,
        blocked: false,
        edit: vi.fn(),
        pending: false,
        create,
        points: { "entry:0": { edit: true, branch: true } },
      }}
    >
      <ConversationTranscript
        {...props}
        entries={[input, output]}
        turns={[imported]}
        blocks={[]}
      />
    </MessageBranches>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Branch in new chat" }));
  expect(create).toHaveBeenCalledWith("entry:0");
});

it("retains live output nodes and reading anchors through repeated saves", () => {
  const view = render(
    <ConversationTranscript
      {...props}
      blocks={[
        { id: "run:message-1", kind: "assistant", text: "Visible reply" },
      ]}
    />,
  );
  const before = screen.getByText("Visible reply");
  const anchor = readingAnchor(before);
  for (const continuation of ["C1", "C2"]) {
    view.rerender(
      <ConversationTranscript
        {...props}
        entries={[input, output]}
        turns={[{ ...turn, end_position: 2 }]}
        blocks={[]}
        continuation={continuation}
      />,
    );
    expect(screen.getByText("Visible reply")).toBe(before);
    expect(readingAnchor(before)).toBe(anchor);
  }
});

it.each([{ mobile: false, sender: true }])(
  "retains first-turn content and the open execution reader when live output moves into the saved preview ($mobile, sender=$sender)",
  async ({ mobile, sender }) => {
    vi.stubGlobal("matchMedia", () => ({
      matches: mobile,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    const queries = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const plan: Schema<"TranscriptEntry"> = {
      position: 1,
      message_kind: "response",
      parts: [{ kind: "thinking", text: "Plan" }],
    };
    const reply = { ...output, position: 2 };
    const savedTurn = { ...turn, turn_id: "attempt-one", end_position: 3 };
    const blocks: DisplayBlock[] = [
      {
        id: "round:input:0",
        kind: "user",
        text: "Prompt",
        metadata: local.parts[0].metadata ?? undefined,
        inputSource: "user",
        inputGroup: "attempt-one",
      },
      { id: "run:plan", kind: "thinking", text: "Plan" },
      { id: "run:reply", kind: "assistant", text: "Visible reply" },
    ];
    const GET = vi
      .fn()
      .mockResolvedValueOnce({
        data: displayFixture({
          continuation_id: "C0",
          entries: [],
          turns: [],
          next_cursor: null,
        }),
      })
      .mockResolvedValueOnce({
        data: displayFixture({
          continuation_id: "C1",
          entries: [input, plan, reply],
          turns: [savedTurn],
          next_cursor: "older",
          earlier_turns_cursor: null,
        }),
      });
    function Transcript({ continuation }: { continuation: string }) {
      const history = useHistory("one", continuation, true);
      const page = history.data?.pages[0];
      return (
        <ConversationTranscript
          threadId="one"
          localInputs={sender ? [local] : []}
          entries={page?.entries ?? []}
          turns={page?.turns ?? []}
          blocks={page?.continuation_id === "C1" ? [] : blocks}
          continuation={page?.continuation_id}
        />
      );
    }
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queries}>
        <TransportContext value={{ client: { GET } } as unknown as Transport}>
          {children}
        </TransportContext>
      </QueryClientProvider>
    );
    const view = render(<Transcript continuation="C0" />, { wrapper });
    await waitFor(() =>
      expect(
        queries.getQueryData(["thread", "one", "history", "C0"]),
      ).toBeTruthy(),
    );
    const toggle = screen.getByRole("button", { name: /Work log/ });
    fireEvent.click(toggle);
    const reader = screen.getByRole("region", { name: "Work log" });
    const prompt = screen.getByText("Prompt");
    const reasoning = screen.getByText("Plan");
    const answer = screen.getByText("Visible reply");
    const anchor = readingAnchor(answer);
    const assertRetained = () => {
      expect(screen.queryByText("Loading turn…")).toBeNull();
      expect(screen.getByText("Prompt")).toBe(prompt);
      expect(screen.getByText("Plan")).toBe(reasoning);
      expect(screen.getByText("Visible reply")).toBe(answer);
      expect(readingAnchor(answer)).toBe(anchor);
      expect(screen.getByRole("region", { name: "Work log" })).toBe(reader);
      expect(toggle.isConnected).toBe(true);
      expect(toggle.getAttribute("aria-expanded")).toBe("true");
    };
    view.rerender(<Transcript continuation="C1" />);
    await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
    assertRetained();
    await waitFor(() =>
      expect(
        queries.getQueryData(["thread", "one", "history", "C1"]),
      ).toBeTruthy(),
    );
    assertRetained();
    expect(GET).toHaveBeenCalledTimes(2);
    view.unmount();
    queries.clear();
  },
);

it("keeps the first turn mounted while the replacement history for an edited second turn loads", async () => {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const first = {
    ...turn,
    end_position: 2,
    final_position: 1,
    output_position: 1,
  };
  const second = {
    ...first,
    turn_id: "two",
    preview: "Edit this",
    input_position: 2,
    end_position: 4,
    final_position: 3,
    output_position: 3,
  };
  const oldPage = {
    continuation_id: "C0",
    entries: [
      input,
      output,
      {
        ...input,
        position: 2,
        parts: [{ kind: "user" as const, text: "Edit this" }],
      },
      {
        ...output,
        position: 3,
        parts: [{ kind: "assistant" as const, text: "Discard this reply" }],
      },
    ],
    turns: [first, second],
    total: 4,
  };
  const replacement = {
    continuation_id: "C1",
    entries: [input, output],
    turns: [first],
    total: 2,
  };
  let finish!: (response: { data: ReturnType<typeof displayFixture> }) => void;
  const GET = vi
    .fn()
    .mockResolvedValueOnce({ data: displayFixture(oldPage) })
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        {children}
      </TransportContext>
    </QueryClientProvider>
  );
  function Transcript({
    continuation,
    rewind,
  }: {
    continuation: string;
    rewind?: ReturnType<typeof rewindHistory>;
  }) {
    const history = useHistory("one", continuation, true, undefined, rewind);
    return (
      <ConversationTranscript
        {...props}
        {...transcriptHistory(history.data?.pages)}
        blocks={[]}
        continuation={history.data?.pages[0]?.continuation_id}
      />
    );
  }
  const view = render(<Transcript continuation="C0" />, { wrapper });
  await screen.findByText("Discard this reply");
  const firstInput = screen.getByText("Prompt");
  const firstReply = screen.getByText("Visible reply");
  const seed = rewindHistory(
    "C1",
    second.input_position * 100 + 1,
    transcriptHistory([
      projectDisplay(displayFixture(oldPage) as Schema<"DisplayWindow">, "one"),
    ]),
  );
  queries.removeQueries({ queryKey: ["thread", "one", "history"] });
  view.rerender(<Transcript continuation="C1" rewind={seed} />);
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
  expect(screen.getByText("Prompt")).toBe(firstInput);
  expect(screen.getByText("Visible reply")).toBe(firstReply);
  expect(screen.queryByText("Edit this")).toBeNull();
  expect(screen.queryByText("Discard this reply")).toBeNull();
  await act(async () => finish({ data: displayFixture(replacement) }));
  await waitFor(() =>
    expect(
      queries.getQueryData(["thread", "one", "history", "C1"]),
    ).toBeTruthy(),
  );
  expect(screen.getByText("Prompt")).toBe(firstInput);
  expect(screen.getByText("Visible reply")).toBe(firstReply);
  view.unmount();
  queries.clear();
});

it("preserves distinct repeated text slots without merging messages", () => {
  const blocks: DisplayBlock[] = [
    { id: "run:first", kind: "assistant", text: "Repeated" },
    { id: "run:plan", kind: "thinking", text: "Plan" },
    { id: "run:second", kind: "assistant", text: "Repeated" },
  ];
  const view = render(<ConversationTranscript {...props} blocks={blocks} />);
  const before = screen.getAllByText("Repeated");
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={[]}
      entries={[
        input,
        {
          ...output,
          parts: [
            { kind: "assistant", text: "Repeated" },
            { kind: "thinking", text: "Plan" },
            { kind: "assistant", text: "Repeated" },
          ],
        },
      ]}
      turns={[{ ...turn, end_position: 2 }]}
      continuation="C1"
    />,
  );
  const after = screen.getAllByText("Repeated");
  expect(after).toHaveLength(2);
  expect(after[0]).toBe(before[0]);
  expect(after[1]).toBe(before[1]);
  expect(readingAnchor(after[0])).not.toBe(readingAnchor(after[1]));
});

it("does not remount an unchanged saved part when a sibling changes, but replaces changed saved text", () => {
  const entries = [
    input,
    {
      ...output,
      parts: [
        { kind: "assistant" as const, text: "Visible reply" },
        { kind: "thinking" as const, text: "First plan" },
      ],
    },
  ];
  const view = render(
    <ConversationTranscript
      {...props}
      blocks={[]}
      entries={entries}
      turns={[{ ...turn, end_position: 2 }]}
    />,
  );
  const answer = screen.getByText("Visible reply");
  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  const reasoning = screen
    .getByText("Thought", { selector: "summary" })
    .closest("details");
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={[]}
      entries={[
        input,
        {
          ...output,
          parts: [output.parts[0], { kind: "thinking", text: "Changed plan" }],
        },
      ]}
      turns={[{ ...turn, end_position: 2 }]}
      continuation="C1"
    />,
  );
  expect(screen.getByText("Visible reply")).toBe(answer);
  expect(
    screen.getByText("Thought", { selector: "summary" }).closest("details"),
  ).not.toBe(reasoning);
});

it("does not transfer live state to changed saved text or to another input boundary", () => {
  const view = render(
    <ConversationTranscript
      {...props}
      blocks={[{ id: "run:reply", kind: "assistant", text: "Visible reply" }]}
    />,
  );
  const answer = screen.getByText("Visible reply");
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={[]}
      entries={[
        input,
        { ...output, parts: [{ kind: "assistant", text: "Different reply" }] },
      ]}
      turns={[{ ...turn, end_position: 2 }]}
      continuation="C1"
    />,
  );
  expect(screen.getByText("Different reply")).not.toBe(answer);
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={[{ id: "run:new", kind: "assistant", text: "Visible reply" }]}
    />,
  );
  const next = screen.getByText("Visible reply");
  const other = {
    ...input,
    parts: previewInput("other", [
      "Other prompt",
    ]) as Schema<"TranscriptPart">[],
  };
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={[]}
      entries={[other, output]}
      turns={[{ ...turn, turn_id: "other", end_position: 2 }]}
      continuation="C2"
    />,
  );
  expect(screen.getByText("Visible reply")).not.toBe(next);
});

it("never assigns a still-live message identity to matching saved text", () => {
  const blocks: DisplayBlock[] = [
    { id: "run:reply", kind: "assistant", text: "Visible reply" },
  ];
  const view = render(<ConversationTranscript {...props} blocks={blocks} />);
  view.rerender(
    <ConversationTranscript
      {...props}
      blocks={blocks}
      entries={[input, output]}
      turns={[{ ...turn, end_position: 2 }]}
      continuation="C1"
    />,
  );
  const messages = screen.getAllByText("Visible reply");
  expect(messages).toHaveLength(2);
  expect(readingAnchor(messages[0])).not.toBe(readingAnchor(messages[1]));
});

it("keeps an observer's second turn separate from completed work (source metadata=false)", () => {
  const parts = [{ kind: "user" as const, text: "Second prompt" }];
  const firstEntries: Schema<"TranscriptEntry">[] = [
    input,
    {
      ...output,
      parts: [
        { kind: "assistant", text: "Old commentary" },
        { kind: "thinking", text: "Old plan" },
      ],
    },
    { ...output, position: 2 },
  ];
  const firstTurn = { ...turn, end_position: 3, final_position: 2 };
  const secondTurn = {
    turn_id: "second-attempt",
    input_position: 3,
    end_position: 6,
    preview: "Second prompt",
  };
  const blocks: DisplayBlock[] = [
    {
      id: "second-item",
      kind: "user",
      text: "Second prompt",
      inputSource: "user",
      inputGroup: "second-attempt",
    },
    { id: "second-plan", kind: "thinking", text: "Second plan" },
    { id: "second-answer", kind: "assistant", text: "Second reply" },
  ];
  const view = render(
    <ConversationTranscript
      {...props}
      entries={firstEntries}
      turns={[firstTurn]}
      blocks={blocks}
    />,
  );
  const oldAnswer = screen.getByText("Visible reply");
  const oldCommentary = screen.getByText("Old commentary");
  const prompt = screen.getByText("Second prompt");
  const answer = screen.getByText("Second reply");
  expect(prompt.closest("[data-turn-id]")?.getAttribute("data-turn-id")).toBe(
    "second-attempt",
  );
  expect(oldCommentary.closest("[data-turn-id]")).toBe(
    oldAnswer.closest("[data-turn-id]"),
  );
  const logs = screen.getAllByRole("button", { name: /Work log/ });
  fireEvent.click(logs[1]);
  const reader = screen.getByRole("region", { name: "Work log" });
  view.rerender(
    <ConversationTranscript
      {...props}
      continuation="C1"
      entries={[
        ...firstEntries,
        {
          position: 3,
          message_kind: "request",
          parts: parts as Schema<"TranscriptPart">[],
        },
        {
          position: 4,
          message_kind: "response",
          parts: [{ kind: "thinking", text: "Second plan" }],
        },
        {
          position: 5,
          message_kind: "response",
          parts: [{ kind: "assistant", text: "Second reply" }],
        },
      ]}
      turns={[firstTurn, secondTurn]}
      blocks={[]}
    />,
  );
  expect(screen.getByText("Second prompt")).toBe(prompt);
  expect(screen.getByText("Second reply")).toBe(answer);
  expect(screen.getByText("Visible reply")).toBe(oldAnswer);
  expect(screen.getByRole("region", { name: "Work log" })).toBe(reader);
  expect(screen.getByText("Old commentary")).toBe(oldCommentary);
});

it("marks only the original local send as the input jump target", () => {
  const id = `input_${"2".repeat(32)}`;
  const steer: LocalInput = {
    ...local,
    id,
    action: "steer",
    parts: previewInput(id, ["Change direction"]),
  };
  render(
    <ConversationTranscript
      {...props}
      entries={[]}
      turns={[]}
      localInputs={[local, steer]}
      blocks={[]}
    />,
  );
  expect(screen.getByText("Prompt").closest("[data-turn-input]")).toBeTruthy();
  expect(
    screen.getByText("Change direction").closest("[data-turn-input]"),
  ).toBeNull();
});

it("keeps accepted preview identity when native turn identity arrives", () => {
  const view = render(
    <ConversationTranscript
      {...props}
      entries={[]}
      turns={[]}
      localInputs={[local]}
      blocks={[]}
    />,
  );
  const prompt = screen.getByText("Prompt");
  view.rerender(
    <ConversationTranscript
      {...props}
      entries={[]}
      turns={[]}
      localInputs={[local]}
      blocks={[
        {
          id: "native-item",
          kind: "user",
          text: "Prompt",
          metadata: local.parts[0].metadata ?? undefined,
          inputSource: "user",
          inputGroup: "native-attempt",
        },
      ]}
    />,
  );
  expect(screen.getByText("Prompt")).toBe(prompt);
  expect(prompt.closest("[data-turn-id]")?.getAttribute("data-turn-id")).toBe(
    "native-attempt",
  );
  view.rerender(
    <ConversationTranscript
      {...props}
      turns={[{ ...turn, turn_id: "native-attempt" }]}
      localInputs={[local]}
      blocks={[]}
      continuation="C1"
    />,
  );
  expect(screen.getByText("Prompt")).toBe(prompt);
});

it.each(["steering", "child"])(
  "does not create a root turn for %s output",
  (kind) => {
    const blocks: DisplayBlock[] = [
      {
        id: "additional-input",
        kind: "user",
        text: "Additional input",
        inputGroup: "other-group",
        inputSource: kind === "steering" ? "steering" : "user",
        subagentRunId: kind === "child" ? "child-run" : undefined,
      },
    ];
    const view = render(
      <ConversationTranscript
        {...props}
        blocks={[
          ...blocks,
          { id: "continued", kind: "assistant", text: "Continued reply" },
        ]}
      />,
    );
    expect(view.container.querySelectorAll("[data-turn-id]")).toHaveLength(1);
    expect(
      screen
        .getByText("Continued reply")
        .closest("[data-turn-id]")
        ?.getAttribute("data-turn-id"),
    ).toBe("round");
  },
);

it.each(["saved", "live preview"])(
  "keeps reasoning hydration behind disclosures (%s)",
  async (mode) => {
    const livePreview = mode === "live preview";
    const GET = vi
      .fn()
      .mockRejectedValueOnce(new Error("Preview unavailable"))
      .mockResolvedValue({
        data: { id: "inline-thought", value: "Complete saved reasoning" },
      });
    const queries = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wire = displayFixture({
      continuation_id: "C0",
      entries: [
        input,
        {
          position: 1,
          message_kind: "response",
          parts: [{ kind: "thinking", text: "Thinking preview" }],
        },
        ...(livePreview ? [] : [{ ...output, position: 2 }]),
      ],
      turns: [
        {
          ...turn,
          end_position: livePreview ? 2 : 3,
          final_position: livePreview ? undefined : 2,
        },
      ],
    });
    const page = projectDisplay(
      {
        ...wire,
        continuation_id: "C0",
        items: wire.items.map((item) =>
          item.kind === "reasoning_message"
            ? {
                ...item,
                content_refs: {
                  text: {
                    id: "inline-thought",
                    size_bytes: 800,
                    media_type: "text/plain",
                    preview: "Thinking preview",
                  },
                },
              }
            : item,
        ),
      } as Schema<"DisplayWindow">,
      "one",
    );
    render(
      <MemoryRouter>
        <QueryClientProvider client={queries}>
          <TransportContext value={{ client: { GET } } as unknown as Transport}>
            <ConversationTranscript
              {...props}
              blocks={[]}
              entries={page.entries}
              turns={page.turns ?? []}
              running={livePreview}
            />
          </TransportContext>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    const log = screen.getByRole("button", { name: /Work log/i });
    expect(GET).not.toHaveBeenCalled();
    if (livePreview) {
      expect(await screen.findByText("Thinking preview")).toBeTruthy();
      expect(GET).not.toHaveBeenCalled();
      queries.clear();
      return;
    }
    fireEvent.click(log);
    const thought = screen.getByText("Thought");
    expect(GET).not.toHaveBeenCalled();
    fireEvent.click(thought);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await screen.findByText("Complete saved reasoning");
    expect(GET).toHaveBeenCalledTimes(2);
    expect(GET.mock.calls[1][1].params.query.ref_id).toBe("inline-thought");
    fireEvent.click(log);
    expect(GET).toHaveBeenCalledTimes(2);
    queries.clear();
  },
);
