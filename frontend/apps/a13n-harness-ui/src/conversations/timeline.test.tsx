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
import type { ReactNode } from "react";
import type { Schema, Transport } from "../transport/client";
import { GuestAccessContext, TransportContext } from "../transport/context";
import "../i18n";
import { ConversationTranscript, MessageText } from "./transcript";
import {
  conversationTitle,
  previewInput,
  type LocalInput,
} from "./local-input";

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
  vi.useRealTimers();
});
// WebUI submissions carry canonical `input_` + 32 hex source IDs.
const submission = (digit: string) => `input_${digit.repeat(32)}`;
const local = (id = submission("1"), text = "Hello"): LocalInput => ({
  id,
  action: "send",
  state: "accepted",
  parts: previewInput(id, [text]),
});
const saved = (parts: Schema<"TranscriptPart">[], position = 0) =>
  ({ position, message_kind: "request", parts }) as Schema<"TranscriptEntry">;

function renderTurnDetails(content: ReactNode, GET: ReturnType<typeof vi.fn>) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        {content}
      </TransportContext>
    </QueryClientProvider>,
  );
}

it.each(["send", "steer"] as const)(
  "echoes authored %s input before server evidence and keeps accepted/saved cutover stable",
  (action) => {
    const input: LocalInput = { ...local(), action, state: "preparing" };
    const view = render(
      <ConversationTranscript
        entries={[]}
        blocks={[]}
        localInputs={[input]}
        threadId="one"
      />,
    );
    // The authored text is readable as soon as Send starts preparing it, and it
    // must keep one node through admission so nothing remounts on the way in.
    const message = screen.getByText("Hello");
    const title = action === "send" ? "Hello" : "Untitled chat";
    expect(conversationTitle(undefined, [input])).toBe(title);
    expect(screen.queryByRole("status")).toBeNull();
    input.state = "pending";
    view.rerender(
      <ConversationTranscript
        entries={[]}
        blocks={[]}
        localInputs={[input]}
        threadId="one"
      />,
    );
    expect(screen.getByText("Hello")).toBe(message);
    expect(conversationTitle(undefined, [input])).toBe(title);
    expect(screen.queryByRole("status")).toBeNull();
    const block = {
      id: "run:input:0",
      kind: "user" as const,
      text: "H",
      metadata: input.parts[0].metadata!,
    };
    view.rerender(
      <ConversationTranscript
        entries={[]}
        blocks={[block]}
        localInputs={[input]}
        threadId="one"
      />,
    );
    expect(screen.getByText("Hello")).toBe(message);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText("H")).toBeNull();
    input.state = "accepted";
    view.rerender(
      <ConversationTranscript
        entries={[]}
        blocks={[{ ...block, text: "Hello" }]}
        localInputs={[input]}
        threadId="one"
      />,
    );
    expect(screen.getByText("Hello")).toBe(message);
    expect(screen.queryByRole("status")).toBeNull();
    view.rerender(
      <ConversationTranscript
        entries={[saved(input.parts as Schema<"TranscriptPart">[])]}
        turns={
          action === "send"
            ? [
                {
                  turn_id: input.id,
                  input_position: 0,
                  end_position: 1,
                  preview: "Hello",
                },
              ]
            : []
        }
        blocks={[block]}
        localInputs={[]}
        continuation="C1"
        threadId="one"
      />,
    );
    expect(screen.getByText("Hello")).toBe(message);
    expect(screen.getAllByText("Hello")).toHaveLength(1);
    expect(screen.queryByRole("status")).toBeNull();
  },
);

it("does not merge identical submissions with distinct source identities", () => {
  const inputs = [local("first"), local("second")];
  render(
    <ConversationTranscript
      entries={[]}
      blocks={[]}
      localInputs={inputs}
      threadId="one"
    />,
  );
  expect(screen.getAllByText("Hello")).toHaveLength(2);
  expect(conversationTitle(undefined, inputs)).toBe("Hello");
});

it("keeps rejected and uncertain local input out of the transcript", () => {
  const rejected = {
    ...local("rejected", "Try again"),
    state: "rejected" as const,
  };
  const unknown = {
    ...local("unknown", "Inspect first"),
    state: "unknown" as const,
  };
  render(
    <ConversationTranscript
      entries={[]}
      blocks={[]}
      localInputs={[rejected, unknown]}
      threadId="one"
    />,
  );
  expect(screen.queryByText("Try again")).toBeNull();
  expect(screen.queryByText("Inspect first")).toBeNull();
  expect(conversationTitle(undefined, [rejected])).toBe("Untitled chat");
  expect(conversationTitle(undefined, [unknown])).toBe("Untitled chat");
  expect(screen.queryByRole("status")).toBeNull();
});

it("preserves unchanged saved nodes across continuations but replaces changed history at the same position", () => {
  const entry = saved([{ kind: "thinking", text: "First plan" }]);
  const view = render(
    <ConversationTranscript
      entries={[entry]}
      blocks={[]}
      localInputs={[]}
      continuation="C1"
      threadId="one"
    />,
  );
  const disclosure = screen.getByText("Thought").closest("details")!;
  act(() => {
    disclosure.open = false;
    fireEvent(disclosure, new Event("toggle"));
  });
  view.rerender(
    <ConversationTranscript
      entries={[{ ...entry }]}
      blocks={[]}
      localInputs={[]}
      continuation="C2"
      threadId="one"
    />,
  );
  expect(screen.getByText("Thought").closest("details")).toBe(disclosure);
  view.rerender(
    <ConversationTranscript
      entries={[saved([{ kind: "thinking", text: "Replaced history" }])]}
      blocks={[]}
      localInputs={[]}
      continuation="C3"
      threadId="one"
    />,
  );
  expect(screen.getByText("Thought").closest("details")).not.toBe(disclosure);
});

it("groups adjacent reasoning across saved entries and the live boundary, but not across prose", () => {
  const entries = [
    saved([{ kind: "thinking", text: "First plan" }]),
    saved([{ kind: "thinking", text: "Second plan" }], 1),
  ];
  render(
    <ConversationTranscript
      entries={entries}
      blocks={[
        { id: "third", kind: "thinking", text: "Third plan", done: true },
        { id: "reply", kind: "assistant", text: "An update" },
        { id: "fourth", kind: "thinking", text: "Fourth plan" },
      ]}
      running
      localInputs={[]}
      threadId="one"
    />,
  );
  const group = screen.getByText("Thought").closest("details")!;
  expect(group.open).toBe(false);
  expect(screen.getByText("First plan").closest("details")).toBe(group);
  expect(screen.getByText("Third plan").closest("details")).toBe(group);
  const active = screen.getByText("Thinking").closest("details")!;
  expect(active.open).toBe(true);
  expect(screen.getByText("Fourth plan").closest("details")).toBe(active);
});

it("renders owned summaries as distinct collapsed Markdown activity, never heading-matches user input", () => {
  render(
    <ConversationTranscript
      threadId="one"
      localInputs={[]}
      entries={[
        saved([
          {
            kind: "user",
            text: "**Handoff body**",
            metadata: { "a13n.context": "handoff" },
          },
          {
            kind: "assistant",
            text: "**Compact body**",
            metadata: { "a13n.context": "compaction" },
          },
          { kind: "user", text: "# Context Summary\n\nAuthored input" },
        ]),
      ]}
      blocks={[]}
    />,
  );
  for (const [title, text] of [
    ["Summary", "Handoff body"],
    ["Compact Summary", "Compact body"],
  ]) {
    const group = screen.getByText(title).closest("details")!;
    expect(group.open).toBe(false);
    expect(group.querySelector("summary")!.textContent).toContain(text);
    expect(group.querySelector("strong")!.textContent).toBe(text);
    expect(group.querySelector("summary")!.textContent).toContain("Saved");
  }
  expect(screen.getByText("Authored input").closest("details")).toBeNull();
  expect(document.querySelectorAll('[class*="userMessage"]')).toHaveLength(1);
});

it("keeps steering and all assistant prose visible between completed execution segments", () => {
  const entries = [
    saved(
      previewInput("round", ["Original input"]) as Schema<"TranscriptPart">[],
      0,
    ),
    saved(
      [
        { kind: "thinking", text: "Internal plan" },
        { kind: "assistant", text: "Progress update" },
      ],
      1,
    ),
    saved(
      previewInput(submission("2"), [
        "Change direction",
      ]) as Schema<"TranscriptPart">[],
      2,
    ),
    saved(
      [
        { kind: "thinking", text: "Final reasoning" },
        { kind: "assistant", text: "Final part one" },
        { kind: "assistant", text: "Final part two" },
      ],
      3,
    ),
  ];
  const turn = {
    turn_id: "round",
    input_position: 0,
    end_position: 4,
    final_position: 3,
    preview: "Original input",
    steering_count: 1,
  };
  const transcript = (continuation?: string) => (
    <ConversationTranscript
      entries={[...entries]}
      turns={[{ ...turn }]}
      blocks={[]}
      localInputs={[]}
      threadId="one"
      continuation={continuation}
    />
  );
  const view = render(transcript());
  const toggles = screen.getAllByRole("button", { name: /Work log/ });
  expect(toggles).toHaveLength(2);
  expect(toggles.map((toggle) => toggle.getAttribute("aria-expanded"))).toEqual(
    ["false", "false"],
  );
  for (const text of [
    "Original input",
    "Progress update",
    "Change direction",
    "Final part one",
    "Final part two",
  ]) {
    expect(
      screen.getByText(text).closest("[data-execution-reader]"),
    ).toBeNull();
    expect(screen.getByText(text).closest("[hidden]")).toBeNull();
  }
  expect(screen.queryByText("Internal plan")).toBeNull();
  expect(screen.queryByText("Final reasoning")).toBeNull();
  fireEvent.click(toggles[0]);
  expect(screen.getByText("Internal plan").closest("[hidden]")).toBeNull();
  expect(screen.queryByText("Final reasoning")).toBeNull();
  view.rerender(transcript("new-head"));
  expect(
    screen
      .getAllByRole("button", { name: /Work log/ })
      .map((toggle) => toggle.getAttribute("aria-expanded")),
  ).toEqual(["true", "false"]);
  fireEvent.click(toggles[1]);
  expect(screen.getByText("Final reasoning").closest("[hidden]")).toBeNull();
  expect(view.container.textContent).toMatch(
    /Original input.*Internal plan.*Progress update.*Change direction.*Final reasoning.*Final part one.*Final part two/s,
  );
});

it("opens missing chat history without inventing an execution segment", async () => {
  const input = saved([{ kind: "user", text: "Original" }], 0);
  const output = saved([{ kind: "assistant", text: "Final" }], 2);
  const GET = vi.fn().mockResolvedValue({
    data: {
      entries: [
        input,
        saved([{ kind: "assistant", text: "Progress" }], 1),
        output,
      ],
    },
  });
  renderTurnDetails(
    <ConversationTranscript
      entries={[input, output]}
      turns={[
        {
          turn_id: "round",
          input_position: 0,
          end_position: 3,
          final_position: 2,
          preview: "Original",
        },
      ]}
      blocks={[]}
      localInputs={[]}
      threadId="one"
      continuation="C0"
      loadDetails
    />,
    GET,
  );
  const gap = screen.getByRole("button", { name: "Show more" });
  expect(gap.closest("[hidden]")).toBeNull();
  expect(GET).not.toHaveBeenCalled();
  fireEvent.click(gap);
  expect(await screen.findByText("Progress")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: /Work log|Show more/ }),
  ).toBeNull();
  for (const text of ["Original", "Final"])
    expect(screen.getAllByText(text)).toHaveLength(1);
});

it("keeps legacy output and a resumed live suffix in chronological order", () => {
  const entries = [
    saved([{ kind: "user", text: "Question" }], 0),
    saved(
      [
        { kind: "thinking", text: "Plan" },
        { kind: "assistant", text: "Progress" },
      ],
      1,
    ),
    saved([{ kind: "assistant", text: "Saved closing answer" }], 2),
  ];
  const view = render(
    <ConversationTranscript
      threadId="one"
      entries={entries}
      turns={[
        {
          turn_id: "round",
          input_position: 0,
          end_position: 3,
          output_position: 2,
          preview: "Question",
        },
      ]}
      blocks={[{ id: "live", kind: "assistant", text: "New progress" }]}
      localInputs={[]}
    />,
  );
  for (const text of ["Progress", "Saved closing answer", "New progress"])
    expect(screen.getByText(text).closest("[hidden]")).toBeNull();
  expect(view.container.textContent).toMatch(
    /Progress.*Saved closing answer.*New progress/s,
  );
  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  expect(screen.getByText("Plan").closest("[hidden]")).toBeNull();
});

it("groups only adjacent notifications in order across saved/live cutover", () => {
  const notice = (text: string, source = "background_process") => ({
    kind: "user" as const,
    text,
    metadata: { "a13n.steering-source": source },
  });
  const parts = [
    notice("Process exited with code 1"),
    notice("Child completed", "async_subagent"),
    { kind: "user" as const, text: "Please investigate the exit" },
    notice("Another process update"),
    { kind: "assistant" as const, text: "Checking now" },
    notice("Another child update", "async_subagent"),
    {
      kind: "tool_call" as const,
      tool_name: "read",
      tool_call_id: "read-1",
      value: {},
    },
    notice("Last process update"),
  ];
  const view = render(
    <ConversationTranscript
      entries={[saved([parts[0]])]}
      blocks={parts.slice(1).map((part, i) => ({
        id: `live-${i}`,
        kind: part.kind === "tool_call" ? "tool" : part.kind,
        text: part.text ?? "{}",
        metadata: "metadata" in part ? part.metadata : undefined,
        name: "tool_name" in part ? part.tool_name : undefined,
      }))}
      localInputs={[]}
      threadId="one"
    />,
  );
  const check = () => {
    const group = screen.getByText("2 background notices").closest("details")!;
    expect(group.open).toBe(false);
    expect(group.querySelectorAll("details")).toHaveLength(0);
    expect(
      [...group.querySelectorAll("pre")].map((node) => node.textContent),
    ).toEqual(["Process exited with code 1", "Child completed"]);
    expect(
      screen.getByText("Please investigate the exit").closest("details"),
    ).toBeNull();
    expect(
      screen.getByText("Another process update").closest("details"),
    ).not.toBe(group);
    expect(
      screen.getByText("Another child update").closest("details"),
    ).not.toBe(screen.getByText("Last process update").closest("details"));
    expect(
      [...view.container.querySelectorAll("details > summary")].filter((node) =>
        /^(2 background notices|Process update|Subagent update)/.test(
          node.textContent ?? "",
        ),
      ),
    ).toHaveLength(4);
  };
  check();
  view.rerender(
    <ConversationTranscript
      entries={parts.map((part, i) => saved([part], i))}
      blocks={[]}
      localInputs={[]}
      threadId="one"
    />,
  );
  check();
});

it.each([false, true])(
  "keeps trailing saved-history gaps reachable before live output (%s)",
  async (live) => {
    const input = saved([{ kind: "user", text: "Prompt" }], 0);
    const GET = vi.fn().mockResolvedValue({
      data: {
        entries: [
          input,
          saved([], 1),
          saved([{ kind: "assistant", text: "Saved progress" }], 2),
        ],
      },
    });
    const view = renderTurnDetails(
      <ConversationTranscript
        threadId="one"
        continuation="C0"
        loadDetails
        entries={[input, saved([], 1)]}
        turns={[
          {
            turn_id: "round",
            input_position: 0,
            end_position: 3,
            preview: "Prompt",
          },
        ]}
        blocks={
          live
            ? [{ id: "progress", kind: "assistant", text: "Live progress" }]
            : []
        }
        localInputs={[]}
      />,
      GET,
    );
    const gap = screen.getByRole("button", { name: "Show more" });
    expect(gap.closest("[hidden]")).toBeNull();
    if (live)
      expect(view.container.textContent).toMatch(/Show more.*Live progress/s);
    expect(GET).not.toHaveBeenCalled();
    fireEvent.click(gap);
    expect(await screen.findByText("Saved progress")).toBeTruthy();
    if (live)
      expect(view.container.textContent).toMatch(
        /Saved progress.*Live progress/s,
      );
  },
);

it("keeps turns separate when their inputs share a provenance source", () => {
  // Background deliveries label provenance, not identity: every one of them
  // carries the same source ID.
  const delivery = (position: number, text: string) =>
    saved(
      [
        {
          kind: "user",
          text,
          metadata: { display: true, source_id: "a13n.async_subagent" },
        },
      ],
      position,
    );
  const turn = (id: string, input: number) => ({
    turn_id: id,
    input_position: input,
    end_position: input + 3,
    final_position: input + 2,
    preview: id,
  });
  const view = render(
    <ConversationTranscript
      threadId="one"
      entries={[
        delivery(0, "First result"),
        saved([{ kind: "thinking", text: "First plan" }], 1),
        saved([{ kind: "assistant", text: "First answer" }], 2),
        delivery(3, "Second result"),
        saved([{ kind: "thinking", text: "Second plan" }], 4),
        saved([{ kind: "assistant", text: "Second answer" }], 5),
      ]}
      turns={[turn("first", 0), turn("second", 3)]}
      localInputs={[]}
      blocks={[]}
    />,
  );
  expect(
    [...view.container.querySelectorAll("[data-turn-id]")].map((element) =>
      element.getAttribute("data-turn-id"),
    ),
  ).toEqual(["first", "second"]);
  const anchors = [
    ...view.container.querySelectorAll<HTMLElement>("[data-reading-anchor]"),
  ].map((element) => element.dataset.readingAnchor);
  expect(new Set(anchors).size).toBe(anchors.length);
  const [first, second] = screen.getAllByRole("button", { name: /Work log/ });
  fireEvent.click(first);
  expect(first.getAttribute("aria-expanded")).toBe("true");
  expect(second.getAttribute("aria-expanded")).toBe("false");
  expect(
    screen.getByRole("region", { name: "Work log" }).textContent,
  ).toContain("First plan");
});

it("keeps mobile inspection open through checkpoint cutover and a requested detail page", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 700px)",
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  const input = saved(
    previewInput("round", ["Prompt"]) as Schema<"TranscriptPart">[],
    0,
  );
  const steering = saved(
    previewInput(submission("2"), [
      "Change direction",
    ]) as Schema<"TranscriptPart">[],
    2,
  );
  const activity = saved([{ kind: "thinking", text: "Latest plan" }], 3);
  const output = saved([{ kind: "assistant", text: "Done" }], 4);
  let finish!: (value: unknown) => void;
  const GET = vi.fn(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const transport = { client: { GET } } as unknown as Transport;
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const turn = {
    turn_id: "round",
    input_position: 0,
    end_position: 1,
    preview: "Prompt",
  };
  const transcript = (checkpoint: boolean) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        <ConversationTranscript
          threadId="one"
          loadDetails
          continuation={checkpoint ? "saved" : "initial"}
          entries={checkpoint ? [input, steering, activity, output] : [input]}
          turns={[
            checkpoint ? { ...turn, end_position: 5, final_position: 4 } : turn,
          ]}
          localInputs={[]}
          blocks={
            checkpoint
              ? []
              : [
                  {
                    id: "run:input:0",
                    kind: "user",
                    text: "Change direction",
                    metadata: steering.parts[0].metadata!,
                  },
                  { id: "live-plan", kind: "thinking", text: "Latest plan" },
                ]
          }
        />
      </TransportContext>
    </QueryClientProvider>
  );
  const view = render(transcript(false));
  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  const reader = await screen.findByRole("region", {
    name: "Work log",
  });
  const dialog = screen.queryByRole("dialog");
  view.rerender(transcript(true));
  expect(screen.getByRole("region", { name: "Work log" })).toBe(reader);
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(GET).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "Show more" }));
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(view.container.textContent).toContain("Loading turn…");
  await act(async () =>
    finish({
      data: {
        entries: [
          input,
          saved([{ kind: "assistant", text: "Earlier progress" }], 1),
          steering,
          activity,
          output,
        ],
      },
    }),
  );
  await waitFor(() =>
    expect(view.container.textContent).toContain("Earlier progress"),
  );
  expect(view.container.textContent).not.toContain("Loading turn…");
  expect(screen.getByRole("region", { name: "Work log" })).toBe(reader);
  expect(screen.getByRole("dialog")).toBe(dialog);
  expect(GET).toHaveBeenCalledTimes(1);
  view.unmount();
  queries.clear();
});

it("deduplicates the current failure in loaded turn history and restores it for older runs", () => {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const entry = saved([
    { kind: "user", text: "Prompt" },
    { kind: "thinking", text: "Inspecting" },
  ]);
  entry.failures = [
    { id: "error", run_id: "failed-run", message: "Saved root failure" },
  ];
  const content = (currentFailureRunId?: string) => (
    <QueryClientProvider client={queries}>
      <TransportContext
        value={{ client: { GET: vi.fn() } } as unknown as Transport}
      >
        <ConversationTranscript
          threadId="one"
          loadDetails
          continuation="saved"
          entries={[entry]}
          turns={[
            {
              turn_id: "turn",
              input_position: 0,
              end_position: 1,
              preview: "Prompt",
            },
          ]}
          blocks={[]}
          localInputs={[]}
          currentFailureRunId={currentFailureRunId}
        />
      </TransportContext>
    </QueryClientProvider>
  );
  const view = render(content("failed-run"));
  fireEvent.click(screen.getByRole("button", { name: /Work log/ }));
  expect(screen.queryByRole("alert")).toBeNull();
  view.rerender(content());
  expect(screen.getByText("Saved root failure")).toBeTruthy();
});

it("keeps same-origin citation URLs readable but unlinked for guests", () => {
  render(
    <GuestAccessContext value={{} as Schema<"ShareAccess">}>
      <MessageText
        text="Claim"
        citations={[
          {
            anchor: { kind: "content", start: 0, end: 5 },
            sources: [
              {
                kind: "web",
                url: `${window.location.origin}/restricted`,
                title: "Private",
              },
            ],
          },
        ]}
      />
    </GuestAccessContext>,
  );
  expect(screen.getByRole("note", { name: "Source 1: Private" })).toBeTruthy();
  fireEvent.click(screen.getByText("Sources (1)"));
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.getByText("Private")).toBeTruthy();
});

it("separates an unconfirmed ACP steer from the active run until its source appears", () => {
  const input: LocalInput = { ...local(), action: "steer", steerReceipt: "r" };
  const renderPreview = (entries: Schema<"TranscriptEntry">[]) => (
    <ConversationTranscript
      threadId="one"
      localInputs={[input]}
      entries={entries}
      blocks={[]}
    />
  );
  const view = render(renderPreview([]));
  expect(screen.getByRole("status").textContent).toBe(
    "Accepted, waiting to appear",
  );
  input.state = "unconfirmed";
  view.rerender(renderPreview([]));
  expect(screen.getByRole("status").textContent).toBe(
    "Previous run · Delivery unconfirmed",
  );
  expect(screen.getByText("Hello").closest("aside")).toBeTruthy();
  expect(screen.getByRole("button", { name: /Copy/ })).toBeTruthy();
  view.rerender(
    renderPreview([saved(input.parts as Schema<"TranscriptPart">[])]),
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getAllByText("Hello")).toHaveLength(1);
});

it("loads only the partial turn whose disclosure was selected", async () => {
  const GET = vi.fn().mockResolvedValue({ data: { entries: [] } });
  const turns = [0, 2].map((position) => ({
    turn_id: `turn-${position}`,
    input_position: position,
    end_position: position + 2,
    preview: `Task ${position}`,
  }));
  const view = renderTurnDetails(
    <ConversationTranscript
      threadId="one"
      continuation="C0"
      loadDetails
      turns={turns}
      entries={turns.map((turn) =>
        saved(
          [
            {
              kind: "user",
              text: turn.preview,
              metadata: { display: true },
            },
          ],
          turn.input_position,
        ),
      )}
      localInputs={[]}
      blocks={[]}
    />,
    GET,
  );
  const older = view.container.querySelector('[data-turn-id="turn-0"]')!;
  const latest = view.container.querySelector('[data-turn-id="turn-2"]')!;
  expect(older.textContent).toContain("Task 0");
  expect(latest.textContent).toContain("Task 2");
  const [olderDetails, latestDetails] = screen.getAllByRole("button", {
    name: "Show more",
  });
  expect(GET).not.toHaveBeenCalled();
  fireEvent.click(latestDetails);
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(1));
  expect(GET.mock.calls[0]?.[1].params.query).toMatchObject({
    turn_id: "turn-2",
  });
  fireEvent.click(olderDetails);
  await waitFor(() => expect(GET).toHaveBeenCalledTimes(2));
  expect(GET.mock.calls[1]?.[1].params.query).toMatchObject({
    turn_id: "turn-0",
  });
});
