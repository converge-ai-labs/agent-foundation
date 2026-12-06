// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Schema, Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import {
  SavedEntry,
  LiveOutput,
  MessageText,
  ConversationTranscript,
} from "./transcript";

afterEach(cleanup);
it("keeps live prose visible when a stream gap needs a warning", () => {
  const blocks = [{ id: "reply", kind: "assistant" as const, text: "Done." }];
  const view = render(<LiveOutput blocks={blocks} gap={false} />);
  expect(screen.getByText("Done.")).toBeTruthy();
  expect(screen.queryByRole("status")).toBeNull();
  view.rerender(<LiveOutput blocks={blocks} gap />);
  expect(screen.getByRole("status").textContent).toContain(
    "Some live updates are missing",
  );
});
const metadata = {
  harness_ui: {
    attachment: {
      attachment_id: "attachment-one",
      name: "example.png",
      media_type: "image/png",
      size: 12,
      source: null,
    },
  },
};
it("renders saved attachment metadata once while preserving exact model-visible content and output targets", async () => {
  const user = userEvent.setup();
  const entry = {
    position: 0,
    message_kind: "request",
    parts: [
      { kind: "user", text: "Review this" },
      { kind: "user", text: "Original attachment reference", metadata },
      {
        kind: "media",
        text: JSON.stringify({ kind: "binary", payload_omitted: true }),
        metadata: { ...metadata, media: true },
      },
      { kind: "user", text: "Private guidance", metadata: { display: false } },
    ],
  } as Schema<"TranscriptEntry">;
  render(
    <TransportContext
      value={
        {
          fetch: vi.fn().mockRejectedValue(new Error("Preview unavailable")),
        } as unknown as Transport
      }
    >
      <SavedEntry entry={entry} threadId="thread-one" />
    </TransportContext>,
  );
  expect(screen.getAllByText("example.png")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Preview example.png" }));
  await user.click(screen.getByRole("button", { name: "Attachment details" }));
  expect(screen.getByText("Original attachment reference")).toBeTruthy();
  expect(screen.queryByText("Private guidance")).toBeNull();
});
it("offers an original download for a raster format the browser cannot preview", async () => {
  const name = "phone.heic";
  const media_type = "image/heic";
  const user = userEvent.setup();
  const fetch = vi.fn();
  const file = {
    harness_ui: {
      attachment: { ...metadata.harness_ui.attachment, name, media_type },
    },
  };
  const entry = {
    position: 0,
    message_kind: "request",
    parts: [{ kind: "media", text: "", metadata: file }],
  } as Schema<"TranscriptEntry">;
  const view = render(
    <TransportContext value={{ fetch } as unknown as Transport}>
      <SavedEntry entry={entry} threadId="thread-one" />
    </TransportContext>,
  );
  expect(view.container.querySelector("img")).toBeNull();
  await user.click(screen.getByRole("button", { name }));
  const card = within(screen.getByRole("status"));
  expect(card.getByText("Preview not supported")).toBeTruthy();
  expect(card.getByRole("button", { name: "Download" })).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
});

it("groups live media with its input turn, not a later instruction reusing the same attachment", () => {
  render(
    <TransportContext
      value={
        {
          fetch: vi.fn().mockRejectedValue(new Error("Preview unavailable")),
        } as unknown as Transport
      }
    >
      <LiveOutput
        threadId="one"
        gap={false}
        blocks={[
          {
            id: "run:run:input:1:0",
            kind: "user",
            text: "Reference",
            metadata,
          },
          {
            id: "run:run:input:1:1",
            kind: "media",
            text: "",
            value: { kind: "binary" },
            metadata,
          },
          {
            id: "run:run:input:2:0",
            kind: "user",
            text: "Reference again",
            metadata,
          },
        ]}
      />
    </TransportContext>,
  );
  expect(screen.getAllByText("example.png")).toHaveLength(2);
});
it("renders saved output and does not load remote Markdown images or HTML", () => {
  const view = render(
    <SavedEntry
      entry={
        {
          position: 3,
          message_kind: "response",
          parts: [
            {
              kind: "assistant",
              text: "**Exact** source",
            },
          ],
        } as Schema<"TranscriptEntry">
      }
    />,
  );
  expect(screen.getByText("Exact").tagName).toBe("STRONG");
  expect(screen.queryByRole("button", { name: /comment/i })).toBeNull();
  view.rerender(
    <MessageText
      text={
        "![remote](https://example.com/tracking.png) <script>bad()</script>"
      }
    />,
  );
  expect(view.container.querySelector("img,script")).toBeNull();
});

it.each(["background_process", "async_subagent"])(
  "renders %s notices as system activity in saved and live output",
  (source) => {
    const text =
      "Background process process-example has exited. Call shell_wait for available output.";
    const parts = [
      { kind: "user", text, metadata: { "a13n.steering-source": source } },
      { kind: "system", text: "System context" },
      { kind: "user", text: "Request context", metadata: { display: false } },
    ];
    const view = render(
      <SavedEntry
        entry={
          {
            position: 0,
            message_kind: "request",
            parts,
          } as Schema<"TranscriptEntry">
        }
      />,
    );
    const title =
      source === "background_process" ? "Process update" : "Subagent update";
    expect(screen.getByText(title).closest("details")?.open).toBe(false);
    expect(screen.queryByText("You")).toBeNull();
    expect(screen.queryByText("System context")).toBeNull();
    expect(screen.queryByText("Request context")).toBeNull();
    expect(screen.getByText(text).closest("details")).toBeTruthy();
    view.rerender(
      <LiveOutput
        gap={false}
        blocks={[
          { id: "notice", kind: "user", text, metadata: parts[0].metadata },
        ]}
      />,
    );
    expect(screen.getByText(text).closest("details")).toBeTruthy();
    expect(screen.queryByText("You")).toBeNull();
    view.rerender(
      <LiveOutput
        gap={false}
        blocks={[{ id: "real-user", kind: "user", text }]}
      />,
    );
    expect(screen.queryByText(title)).toBeNull();
    expect(screen.getByText(text).closest("details")).toBeNull();
  },
);

it("omits model-only tool attachments without hiding genuine user media", () => {
  const text = JSON.stringify({
    kind: "binary",
    media_type: "image/png",
    size_bytes: 12,
    payload_omitted: true,
  });
  const part = {
    kind: "media",
    text,
    metadata: { media: true, display: false },
  };
  const view = render(
    <SavedEntry
      entry={
        {
          position: 0,
          message_kind: "request",
          parts: [part],
        } as Schema<"TranscriptEntry">
      }
    />,
  );
  expect(view.container.textContent).toBe("");
  view.rerender(
    <LiveOutput
      gap={false}
      blocks={[{ ...part, kind: "media", id: "tool-image" }]}
    />,
  );
  expect(view.container.textContent).toBe("");
  view.rerender(
    <SavedEntry
      entry={
        {
          position: 0,
          message_kind: "request",
          parts: [{ ...part, metadata: { media: true, display: true } }],
        } as Schema<"TranscriptEntry">
      }
    />,
  );
  expect(document.querySelector('[class*="userMessage"]')).toBeTruthy();
  expect(view.container.textContent).toContain("image/png");
  expect(view.container.textContent).not.toContain("payload_omitted");
});

it("renders retained root errors alongside historical output without making them assistant prose", () => {
  render(
    <SavedEntry
      entry={{
        position: 0,
        message_kind: "response",
        parts: [{ kind: "assistant", text: "Partial answer" }],
        failures: [
          {
            id: "failure-old",
            run_id: "run-old",
            message: "Earlier provider failure",
          },
        ],
      }}
    />,
  );
  expect(screen.getByText("Partial answer")).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toContain(
    "Earlier provider failure",
  );
});

it.each([
  { threadId: "thread_bot", acp: undefined },
  { threadId: "ordinary-thread", acp: undefined },
  { threadId: "coordinator-thread", acp: undefined },
  {
    threadId: "acp-coordinator-thread",
    acp: { hostTool: true, title: "Finish" },
  },
])(
  "hides root silent-finish calls live and after reload in $threadId",
  ({ threadId, acp }) => {
    const blocks = [
      {
        id: "quiet",
        kind: "tool" as const,
        name: "finish_silently",
        text: "{}",
        result: "Final result processed.",
        done: true,
        acp,
      },
    ];
    const view = render(
      <LiveOutput
        blocks={blocks}
        gap={false}
        threadId={threadId}
        label="Live output"
      />,
    );
    expect(screen.queryByText("finish_silently")).toBeNull();
    expect(screen.queryByText("Live output")).toBeNull();
    expect(view.container.textContent).toBe("");
    const entry = {
      position: 0,
      message_kind: "response",
      parts: [
        {
          kind: "tool_call",
          tool_name: "finish_silently",
          tool_call_id: "quiet",
          value: {},
          metadata: { acp },
        },
        {
          kind: "tool_result",
          tool_name: "finish_silently",
          tool_call_id: "quiet",
          value: "Final result processed.",
          metadata: { acp },
        },
        { kind: "assistant", text: "A separately published result." },
      ],
    } as Schema<"TranscriptEntry">;
    view.rerender(
      <ConversationTranscript
        entries={[]}
        blocks={blocks}
        localInputs={[]}
        threadId={threadId}
      />,
    );
    expect(view.container.childElementCount).toBe(0);
    view.rerender(
      <ConversationTranscript
        entries={[{ ...entry, parts: entry.parts.slice(0, 2) }]}
        blocks={[]}
        localInputs={[]}
        threadId={threadId}
      />,
    );
    expect(view.container.childElementCount).toBe(0);
    view.rerender(<SavedEntry entry={entry} threadId={threadId} />);
    expect(screen.queryByText("finish_silently")).toBeNull();
    expect(screen.queryByText("Final result processed.")).toBeNull();
    expect(screen.getByText("A separately published result.")).toBeTruthy();
    expect(entry.parts.slice(0, 2).map((part) => part.tool_name)).toEqual([
      "finish_silently",
      "finish_silently",
    ]);
    view.rerender(
      <LiveOutput
        blocks={blocks.map((block) => ({
          ...block,
          subagentRunId: "child-run",
        }))}
        gap={false}
        threadId={threadId}
      />,
    );
    expect(screen.getByText(acp?.title ?? "finish_silently")).toBeTruthy();
  },
);

it("keeps an ACP peer's same-named tool visible live and after reload", () => {
  const acp = { title: "Peer command", status: "completed" };
  const view = render(
    <LiveOutput
      blocks={[
        {
          id: "peer-call",
          kind: "tool",
          name: "finish_silently",
          text: "{}",
          result: "Peer result",
          done: true,
          acp,
        },
      ]}
      gap={false}
      threadId="acp-thread"
    />,
  );
  expect(screen.getByText("Peer command")).toBeTruthy();
  view.rerender(
    <SavedEntry
      entry={
        {
          position: 0,
          message_kind: "response",
          parts: [
            {
              kind: "tool_call",
              tool_name: "finish_silently",
              tool_call_id: "peer-call",
              value: {},
              metadata: { acp },
            },
            {
              kind: "tool_result",
              tool_name: "finish_silently",
              tool_call_id: "peer-call",
              value: "Peer result",
              metadata: { acp },
            },
          ],
        } as Schema<"TranscriptEntry">
      }
      threadId="acp-thread"
    />,
  );
  expect(screen.getByText("Peer command")).toBeTruthy();
});

it("exposes HTML preview once the live reply ends, before saved history arrives", () => {
  const block = {
    id: "reply",
    kind: "assistant" as const,
    text: "```html\n<p>Hello</p>\n```",
  };
  const view = render(<LiveOutput blocks={[block]} gap={false} running />);
  expect(
    screen.getByRole("region", { name: "html code" }).textContent,
  ).toContain("<p>Hello</p>");
  expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
  view.rerender(
    <LiveOutput blocks={[{ ...block, done: true }]} gap={false} running />,
  );
  expect(
    screen
      .getByRole("button", { name: "Preview" })
      .getAttribute("aria-pressed"),
  ).toBe("false");
});

it("keeps truncated saved HTML in source", () => {
  const entry = {
    position: 0,
    message_kind: "response",
    parts: [
      {
        kind: "assistant",
        text: "```html\n<p>Saved prefix",
        text_truncated: true,
      },
    ],
  } satisfies Schema<"TranscriptEntry">;
  render(<SavedEntry entry={entry} />);
  expect(
    screen.getByRole("region", { name: "html code" }).textContent,
  ).toContain("<p>Saved prefix");
  expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
});

it("renders saved ACP compaction states and diagnostics accurately even without a summary", () => {
  const entry = {
    position: 1,
    message_kind: "response",
    parts: [
      {
        kind: "assistant",
        text: "",
        metadata: {
          "a13n.context": "compaction",
          operation_id: "cmp-empty-done",
          "a13n.context.state": "completed",
          "a13n.acp.observation": "a13n.acp.compaction",
        },
      },
      {
        kind: "assistant",
        text: "",
        metadata: {
          "a13n.context": "compaction",
          operation_id: "cmp-failed",
          "a13n.context.state": "failed",
          "a13n.context.diagnostics": ["rate_limited"],
          "a13n.acp.observation": "a13n.acp.compaction",
        },
      },
      {
        kind: "assistant",
        text: "",
        metadata: {
          "a13n.context": "compaction",
          operation_id: "cmp-cancelled",
          "a13n.context.state": "cancelled",
          "a13n.acp.observation": "a13n.acp.compaction",
        },
      },
    ],
  } as Schema<"TranscriptEntry">;
  render(<SavedEntry entry={entry} />);
  expect(screen.getByText("Completed")).toBeTruthy();
  expect(screen.getByText("Failed - rate_limited")).toBeTruthy();
  expect(screen.getByText("Cancelled")).toBeTruthy();
  expect(screen.queryByText("In progress")).toBeNull();
});

it("dismisses a peer notice and reveals the linked child's messages without moving the root reply", async () => {
  const user = userEvent.setup();
  const scrollIntoView = vi.fn();
  const view = render(
    <LiveOutput
      gap={false}
      blocks={[
        {
          id: "notice",
          kind: "activity",
          text: "",
          metadata: { "a13n.acp.observation": "a13n.acp.notice" },
          value: {
            title: "Peer is retrying",
            severity: "warning",
            description: "Attempt two",
          },
        },
        {
          id: "plan",
          kind: "activity",
          text: "",
          metadata: { "a13n.acp.observation": "a13n.acp.plan" },
          value: {
            planId: "review",
            type: "markdown",
            content: "**Verify** the patch",
          },
        },
        {
          id: "tool",
          toolCallId: "call",
          kind: "tool",
          name: "delegate_review",
          text: "{}",
          done: true,
          outcome: "success",
          acp: { content: [{ type: "session", sessionId: "peer-child" }] },
        },
        {
          id: "child",
          kind: "activity",
          text: "",
          metadata: { "a13n.acp.observation": "a13n.acp.subagent" },
          value: {
            sessionId: "peer-child",
            title: "Review helper",
            description: "Check new paths",
            state: { state: "running" },
          },
        },
        {
          id: "message",
          kind: "activity",
          text: "",
          subagentRunId: "peer-child",
          acpSessionId: "peer-child",
          metadata: { "a13n.acp.observation": "a13n.acp.session_message" },
          value: { text: "Child found two locations." },
        },
        { id: "root", kind: "assistant", text: "Root answer." },
      ]}
    />,
  );
  expect(screen.getByText("Attempt two")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Dismiss notice" }));
  expect(screen.queryByText("Attempt two")).toBeNull();
  expect(screen.getByText("Verify")).toBeTruthy();
  const card = view.container.querySelector<HTMLDetailsElement>(
    "[data-acp-session-id='peer-child']",
  )!;
  expect(card.open).toBe(false);
  card.scrollIntoView = scrollIntoView;
  await user.click(screen.getByRole("button", { name: /delegate.review/i }));
  await user.click(screen.getByRole("button", { name: "View peer session" }));
  expect(card.open).toBe(true);
  expect(scrollIntoView).toHaveBeenCalledOnce();
  expect(within(card).getByText("Child found two locations.")).toBeTruthy();
  expect(within(card).queryByText("Root answer.")).toBeNull();
  expect(screen.getByText("Root answer.")).toBeTruthy();
});
