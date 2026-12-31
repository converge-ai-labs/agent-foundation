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

it("renders background_process notices as system activity in saved and live output", () => {
  const text =
    "Background process process-example has exited. Call shell_wait for available output.";
  const parts = [
    {
      kind: "user",
      text,
      metadata: { "a13n.steering-source": "background_process" },
    },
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
  const title = "Process update";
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
});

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

it("hides legacy wrapped Antigravity finish_silently calls and results without splitting tool groups", () => {
  const wrappedHostArgs = JSON.stringify({
    ServerName: "harness-host",
    ToolName: "finish_silently",
    Arguments: {},
  });
  const wrappedOtherArgs = JSON.stringify({
    ServerName: "other-mcp",
    ToolName: "finish_silently",
    Arguments: {},
  });
  const hostAcp = {
    title: "MCP Tool finish_silently",
    name: "call_mcp_tool",
    status: "completed",
  };
  const entry = {
    position: 0,
    message_kind: "response",
    parts: [
      {
        kind: "tool_call",
        tool_name: "view",
        tool_call_id: "r1",
        value: { file_path: "a.py" },
      },
      {
        kind: "tool_result",
        tool_name: "view",
        tool_call_id: "r1",
        value: "ok",
      },
      {
        kind: "tool_call",
        tool_name: "call_mcp_tool",
        tool_call_id: "legacy-quiet",
        value: wrappedHostArgs,
        metadata: { acp: hostAcp },
      },
      {
        kind: "tool_result",
        tool_name: "call_mcp_tool",
        tool_call_id: "legacy-quiet",
        value: '{"ok":true,"silent":true}',
        metadata: { acp: hostAcp },
      },
      {
        kind: "tool_call",
        tool_name: "view",
        tool_call_id: "r2",
        value: { file_path: "b.py" },
      },
      {
        kind: "tool_result",
        tool_name: "view",
        tool_call_id: "r2",
        value: "ok",
      },
    ],
  } as Schema<"TranscriptEntry">;
  const view = render(<SavedEntry entry={entry} threadId="acp-legacy" />);
  expect(screen.queryByText("MCP Tool finish_silently")).toBeNull();
  expect(screen.queryByText("call_mcp_tool")).toBeNull();
  expect(screen.getByText("Explored 2 files")).toBeTruthy();

  view.rerender(
    <LiveOutput
      blocks={[
        {
          id: "live-legacy-host",
          kind: "tool",
          name: "call_mcp_tool",
          text: wrappedHostArgs,
          result: '{"ok":true,"silent":true}',
          done: true,
          acp: hostAcp,
        },
        {
          id: "live-legacy-other",
          kind: "tool",
          name: "call_mcp_tool",
          text: wrappedOtherArgs,
          result: '{"ok":true}',
          done: true,
          acp: { title: "Other MCP finish_silently", name: "call_mcp_tool" },
        },
      ]}
      gap={false}
      threadId="acp-legacy"
    />,
  );
  expect(screen.queryByText("MCP Tool finish_silently")).toBeNull();
  expect(screen.getByText("Other MCP finish_silently")).toBeTruthy();
});

it("renders standalone Goal markers as styled pills, suppresses streaming prefixes, and strips markers from Copy", async () => {
  const user = userEvent.setup();
  const writeText = vi.spyOn(navigator.clipboard, "writeText");
  const view = render(
    <ConversationTranscript
      entries={[
        {
          position: 0,
          message_kind: "request",
          parts: [{ kind: "user", text: "Verify everything." }],
        } as Schema<"TranscriptEntry">,
        {
          position: 1,
          message_kind: "response",
          parts: [
            {
              kind: "assistant",
              text: "Verified every requirement.\n[GOAL_COMPLETE]",
            },
          ],
        } as Schema<"TranscriptEntry">,
      ]}
      blocks={[]}
      localInputs={[]}
      turns={[
        {
          turn_id: "turn-0",
          input_position: 0,
          end_position: 2,
          final_position: 1,
          preview: "Verify everything.",
        },
      ]}
      threadId="goal-thread"
    />,
  );
  expect(screen.getByText("Verified every requirement.")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain(
    "Agent reported complete",
  );
  expect(view.container.textContent).not.toContain("[GOAL_COMPLETE]");
  await user.click(
    screen.getAllByRole("button", { name: "Copy message" }).at(-1)!,
  );
  expect(writeText).toHaveBeenLastCalledWith("Verified every requirement.");

  // Marker-only reply renders only the styled badge with no empty prose paragraph.
  view.rerender(
    <SavedEntry
      entry={
        {
          position: 1,
          message_kind: "response",
          parts: [{ kind: "assistant", text: "[GOAL_BLOCKED]" }],
        } as Schema<"TranscriptEntry">
      }
      threadId="goal-thread"
    />,
  );
  expect(screen.getByRole("status").textContent).toContain(
    "Agent reported blocked",
  );
  expect(view.container.textContent).not.toContain("[GOAL_BLOCKED]");
  expect(view.container.querySelector("[data-markdown-root]")).toBeNull();

  // Streaming partial prefix stays hidden until resolved.
  view.rerender(
    <LiveOutput
      blocks={[
        {
          id: "stream-1",
          kind: "assistant",
          text: "Checked tests.\n[GOAL_COM",
          done: false,
        },
      ]}
      running
      gap={false}
      threadId="goal-thread"
    />,
  );
  expect(screen.getByText("Checked tests.")).toBeTruthy();
  expect(view.container.textContent).not.toContain("[GOAL_COM");

  // Inline mentions remain literal prose.
  view.rerender(
    <SavedEntry
      entry={
        {
          position: 2,
          message_kind: "response",
          parts: [
            {
              kind: "assistant",
              text: "Mention `[GOAL_COMPLETE]` inline without turning it into a pill.",
            },
          ],
        } as Schema<"TranscriptEntry">
      }
      threadId="goal-thread"
    />,
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByText("[GOAL_COMPLETE]")).toBeTruthy();

  // Indented Markdown code blocks keep literal marker lines intact in render and Copy.
  const indentedExample =
    "Example:\n\n    first line\n    [GOAL_COMPLETE]\n    last line";
  view.rerender(
    <ConversationTranscript
      entries={[
        {
          position: 2,
          message_kind: "request",
          parts: [{ kind: "user", text: "Show an indented code example." }],
        } as Schema<"TranscriptEntry">,
        {
          position: 3,
          message_kind: "response",
          parts: [{ kind: "assistant", text: indentedExample }],
        } as Schema<"TranscriptEntry">,
      ]}
      blocks={[]}
      localInputs={[]}
      turns={[
        {
          turn_id: "turn-3",
          input_position: 2,
          end_position: 4,
          final_position: 3,
          preview: "Show an indented code example.",
        },
      ]}
      threadId="goal-thread"
    />,
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(view.container.querySelector("pre code")?.textContent).toContain(
    "first line\n[GOAL_COMPLETE]\nlast line",
  );
  await user.click(
    screen.getAllByRole("button", { name: "Copy message" }).at(-1)!,
  );
  expect(writeText).toHaveBeenLastCalledWith(indentedExample);

  // Streaming unterminated exact marker stays hidden until finalized or extended into prose.
  view.rerender(
    <LiveOutput
      blocks={[
        {
          id: "stream-exact",
          kind: "assistant",
          text: "[GOAL_COMPLETE]",
          done: false,
        },
      ]}
      running
      gap={false}
      threadId="goal-thread"
    />,
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(view.container.textContent).not.toContain("[GOAL_COMPLETE]");

  view.rerender(
    <LiveOutput
      blocks={[
        {
          id: "stream-exact",
          kind: "assistant",
          text: "[GOAL_COMPLETE] is a marker",
          done: true,
        },
      ]}
      running={false}
      gap={false}
      threadId="goal-thread"
    />,
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByText("[GOAL_COMPLETE] is a marker")).toBeTruthy();
});

it("remaps citations after stripping leading Goal markers and keeps reused call IDs and early peer tools visible", () => {
  const citedText = "[GOAL_COMPLETE]\nClaim. More text";
  const claimStart = citedText.indexOf("Claim.");
  const claimEnd = claimStart + "Claim.".length;
  const wrappedHostArgs = JSON.stringify({
    ServerName: "harness-host",
    ToolName: "finish_silently",
    Arguments: {},
  });
  const view = render(
    <ConversationTranscript
      entries={[
        {
          position: 0,
          message_kind: "response",
          parts: [
            {
              kind: "tool_call",
              tool_name: "call_mcp_tool",
              tool_call_id: "c1",
              value: wrappedHostArgs,
              metadata: { acp: { name: "call_mcp_tool" } },
            },
            {
              kind: "tool_result",
              tool_name: "call_mcp_tool",
              tool_call_id: "c1",
              value: '{"ok":true}',
              metadata: { acp: { name: "call_mcp_tool" } },
            },
          ],
        } as Schema<"TranscriptEntry">,
        {
          position: 1,
          message_kind: "response",
          parts: [
            {
              kind: "tool_call",
              tool_name: "view",
              tool_call_id: "c1",
              value: { file_path: "spec.md" },
            },
            {
              kind: "tool_result",
              tool_name: "view",
              tool_call_id: "c1",
              value: "ok",
            },
            {
              kind: "assistant",
              text: citedText,
              citations: [
                {
                  sources: [
                    {
                      kind: "web",
                      url: "https://example.com/spec",
                      title: "Spec",
                    },
                  ],
                  anchor: {
                    kind: "content",
                    start: claimStart,
                    end: claimEnd,
                  },
                },
              ],
            },
          ],
        } as Schema<"TranscriptEntry">,
      ]}
      blocks={[
        {
          id: "live-peer-early",
          kind: "tool",
          name: "finish_silently",
          text: "{}",
          acpPeerTool: true,
          done: false,
        },
      ]}
      localInputs={[]}
      running
      threadId="goal-citations"
    />,
  );
  // Later view tool reusing c1 stays visible while earlier legacy finish_silently stays hidden.
  expect(screen.queryByText("call_mcp_tool")).toBeNull();
  expect(screen.getByText("spec.md")).toBeTruthy();
  // Early private ACP peer tool without acp metadata stays visible.
  expect(screen.getByText("finish_silently")).toBeTruthy();
  // Citation anchor shifts cleanly onto "Claim." rather than drifting past the stripped marker.
  const paragraph = view.container.querySelector("[data-markdown-root] p");
  expect(paragraph?.textContent).toBe("Claim.example.com[1] More text");
  expect(screen.getByRole("status").textContent).toContain(
    "Agent reported complete",
  );
});
