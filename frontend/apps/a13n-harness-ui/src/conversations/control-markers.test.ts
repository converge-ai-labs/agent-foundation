import { expect, it } from "vitest";
import type { Schema } from "../transport/client";
import {
  FINISH_SILENTLY_MARKER,
  GOAL_BLOCKED_MARKER,
  GOAL_COMPLETE_MARKER,
  isQuietCompletionTool,
  quietCompletionParts,
  remapCitations,
  stripControlMarkers,
  stripControlMarkersWithRanges,
} from "./control-markers";

it("strips standalone Goal and quiet-completion markers while preserving inline prose and code blocks", () => {
  const inline = `Use \`${GOAL_COMPLETE_MARKER}\` or ${GOAL_BLOCKED_MARKER} only when finished.\n- ${GOAL_COMPLETE_MARKER}`;
  expect(stripControlMarkers(inline)).toEqual({
    text: inline,
    goalMarker: undefined,
  });

  const codeBlock = [
    "```python",
    `MARKER = "${GOAL_COMPLETE_MARKER}"`,
    GOAL_COMPLETE_MARKER,
    "```",
  ].join("\n");
  expect(stripControlMarkers(codeBlock)).toEqual({
    text: codeBlock,
    goalMarker: undefined,
  });

  const indentedCode = [
    "Example:",
    "",
    "    first line",
    `    ${GOAL_COMPLETE_MARKER}`,
    "    last line",
  ].join("\n");
  expect(stripControlMarkers(indentedCode)).toEqual({
    text: indentedCode,
    goalMarker: undefined,
  });
  expect(stripControlMarkers(`\t${GOAL_BLOCKED_MARKER}`)).toEqual({
    text: `\t${GOAL_BLOCKED_MARKER}`,
    goalMarker: undefined,
  });
  expect(
    stripControlMarkers(`    ${GOAL_COMPLETE_MARKER.slice(0, 6)}`, {
      streaming: true,
    }),
  ).toEqual({
    text: `    ${GOAL_COMPLETE_MARKER.slice(0, 6)}`,
    goalMarker: undefined,
  });

  expect(
    stripControlMarkers(`All checks passed.\n${GOAL_COMPLETE_MARKER}`),
  ).toEqual({
    text: "All checks passed.",
    goalMarker: "complete",
  });
  expect(
    stripControlMarkers(`\`\`\`\n${GOAL_COMPLETE_MARKER}\n\`\`\``),
  ).toEqual({
    text: "",
    goalMarker: "complete",
  });
  expect(
    stripControlMarkers(
      `Need credentials.\n${GOAL_COMPLETE_MARKER}\n${GOAL_BLOCKED_MARKER}`,
    ),
  ).toEqual({
    text: "Need credentials.",
    goalMarker: "blocked",
  });
  expect(
    stripControlMarkers(`Already posted.\n${FINISH_SILENTLY_MARKER}`),
  ).toEqual({
    text: "Already posted.",
    goalMarker: undefined,
  });
  expect(stripControlMarkers(FINISH_SILENTLY_MARKER)).toEqual({
    text: "",
    goalMarker: undefined,
  });
  const taggedQuietFence = `\`\`\`text\n${FINISH_SILENTLY_MARKER}\n\`\`\``;
  expect(stripControlMarkers(taggedQuietFence)).toEqual({
    text: taggedQuietFence,
    goalMarker: undefined,
  });
});

it("suppresses incomplete or unterminated trailing control markers only while streaming outside fences", () => {
  expect(stripControlMarkers("Done.\n[GOAL_COM", { streaming: true })).toEqual({
    text: "Done.",
    goalMarker: undefined,
  });
  expect(
    stripControlMarkers(GOAL_COMPLETE_MARKER, { streaming: true }),
  ).toEqual({
    text: "",
    goalMarker: undefined,
  });
  expect(
    stripControlMarkers(`${GOAL_COMPLETE_MARKER} is a marker`, {
      streaming: true,
    }),
  ).toEqual({
    text: `${GOAL_COMPLETE_MARKER} is a marker`,
    goalMarker: undefined,
  });
  expect(stripControlMarkers("[FIN", { streaming: true })).toEqual({
    text: "",
    goalMarker: undefined,
  });
  expect(stripControlMarkers("Done.\n[Note", { streaming: true })).toEqual({
    text: "Done.\n[Note",
    goalMarker: undefined,
  });
  expect(stripControlMarkers("```\n[GOAL_COM", { streaming: true })).toEqual({
    text: "```\n[GOAL_COM",
    goalMarker: undefined,
  });
});

it("remaps Unicode code-point citation anchors across stripped control-marker spans", () => {
  const leading = `${GOAL_COMPLETE_MARKER}\n🚀 Claim. More text`;
  const leadingStart = [...`${GOAL_COMPLETE_MARKER}\n🚀 `].length;
  const leadingEnd = leadingStart + [..."Claim."].length;
  const parsed = stripControlMarkersWithRanges(leading);
  expect(parsed.text).toBe("🚀 Claim. More text");
  expect(parsed.goalMarker).toBe("complete");
  const remapped = remapCitations(
    [
      {
        sources: [{ kind: "web", url: "https://example.com", title: "Spec" }],
        anchor: { kind: "content", start: leadingStart, end: leadingEnd },
      },
    ],
    parsed.removedRanges,
    [...parsed.text].length,
  );
  expect(remapped?.[0]?.anchor).toEqual({
    kind: "content",
    start: [..."🚀 "].length,
    end: [..."🚀 Claim."].length,
  });

  const trailing = `Claim.\n\n${GOAL_COMPLETE_MARKER}`;
  const trailingParsed = stripControlMarkersWithRanges(trailing);
  expect(trailingParsed.text).toBe("Claim.");
  expect(trailingParsed.removedRanges).toEqual([[6, [...trailing].length]]);
  const trailingRemapped = remapCitations(
    [
      {
        sources: [{ kind: "web", url: "https://example.com", title: "Spec" }],
        anchor: { kind: "content", start: 0, end: 6 },
      },
    ],
    trailingParsed.removedRanges,
    [...trailingParsed.text].length,
  );
  expect(trailingRemapped?.[0]?.anchor).toEqual({
    kind: "content",
    start: 0,
    end: 6,
  });
});

it("identifies native, ACP host, and legacy wrapped Antigravity finish_silently calls without cross-run collisions", () => {
  expect(isQuietCompletionTool("finish_silently", undefined)).toBe(true);
  expect(
    isQuietCompletionTool("finish_silently", undefined, undefined, {
      acpPeer: true,
    }),
  ).toBe(false);
  expect(
    isQuietCompletionTool("finish_silently", { hostTool: true }, undefined, {
      acpPeer: true,
    }),
  ).toBe(true);
  expect(isQuietCompletionTool("finish_silently", { title: "Peer" })).toBe(
    false,
  );
  const wrappedHost = JSON.stringify({
    ServerName: "harness-host",
    ToolName: "finish_silently",
    Arguments: {},
  });
  expect(
    isQuietCompletionTool(
      "call_mcp_tool",
      { name: "call_mcp_tool", title: "MCP Tool finish_silently" },
      wrappedHost,
    ),
  ).toBe(true);
  expect(
    isQuietCompletionTool(
      "call_mcp_tool",
      { name: "call_mcp_tool", title: "MCP Tool finish_silently" },
      JSON.stringify({
        ServerName: "other-server",
        ToolName: "finish_silently",
        Arguments: {},
      }),
    ),
  ).toBe(false);

  const quietCall = {
    kind: "tool_call",
    tool_name: "call_mcp_tool",
    tool_call_id: "c1",
    value: wrappedHost,
    metadata: { acp: { name: "call_mcp_tool" } },
  } as Schema<"TranscriptPart">;
  const quietResult = {
    kind: "tool_result",
    tool_name: "call_mcp_tool",
    tool_call_id: "c1",
    value: '{"ok":true}',
    metadata: { acp: { name: "call_mcp_tool" } },
  } as Schema<"TranscriptPart">;
  const reusedViewCall = {
    kind: "tool_call",
    tool_name: "view",
    tool_call_id: "c1",
    value: { file_path: "a.py" },
  } as Schema<"TranscriptPart">;
  const reusedViewResult = {
    kind: "tool_result",
    tool_name: "view",
    tool_call_id: "c1",
    value: "contents",
  } as Schema<"TranscriptPart">;
  const hidden = quietCompletionParts([
    {
      position: 0,
      message_kind: "response",
      parts: [quietCall, quietResult],
    } as Schema<"TranscriptEntry">,
    {
      position: 1,
      message_kind: "response",
      parts: [reusedViewCall, reusedViewResult],
    } as Schema<"TranscriptEntry">,
  ]);
  expect(hidden.has(quietCall)).toBe(true);
  expect(hidden.has(quietResult)).toBe(true);
  expect(hidden.has(reusedViewCall)).toBe(false);
  expect(hidden.has(reusedViewResult)).toBe(false);
});

it("recognizes a CRLF boundary but not a Unicode line separator", () => {
  expect(stripControlMarkers(`Done.\r\n${GOAL_COMPLETE_MARKER}\r\n`)).toEqual({
    text: "Done.",
    goalMarker: "complete",
  });
  const joined = `Done.\u2028${GOAL_COMPLETE_MARKER}`;
  expect(stripControlMarkers(joined)).toEqual({
    text: joined,
    goalMarker: undefined,
  });
});
