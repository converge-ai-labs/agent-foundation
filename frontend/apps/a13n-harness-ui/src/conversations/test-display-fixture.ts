import type { Schema } from "../transport/client";

// Scenario fixtures describe visible rows; the mocked HTTP boundary speaks /display.
type FixtureRow = Omit<Schema<"TranscriptEntry">, "parts"> & {
  parts: (Omit<Schema<"TranscriptPart">, "metadata" | "kind"> & {
    metadata?: Schema<"TranscriptPart">["metadata"] | null;
    kind: string;
  })[];
};
type FixturePage = Omit<
  Partial<Schema<"TranscriptPage">>,
  "entries" | "boundary_entries"
> & {
  entries?: FixtureRow[];
  boundary_entries?: FixtureRow[];
};

export function displayFixture(page: FixturePage) {
  const offset = (position: number | null | undefined) =>
    position == null ? position : position * 100 + 1;
  const input = [...(page.entries ?? []), ...(page.boundary_entries ?? [])];
  const entries = [
    ...new Map(input.map((entry) => [entry.position, entry])).values(),
  ];
  return {
    continuation_id: page.continuation_id,
    completion_version: page.completion_version ?? 0,
    position: { attempt: 0, sequence: 0 },
    earlier_cursor: page.earlier_turns_cursor ?? page.next_cursor,
    later_cursor: page.later_turns_cursor ?? page.newer_cursor,
    items: entries
      .sort((a, b) => a.position - b.position)
      .flatMap((entry) =>
        entry.parts.map((part, index) => {
          const id = part.display_id ?? `display:${entry.position}:${index}`;
          const content = {
            metadata: part.metadata,
            text: part.text,
          } as Record<string, unknown>;
          let kind = "observation";
          if (
            [
              "user",
              "assistant",
              "media",
              "thinking",
              "text",
              "attachment",
            ].includes(part.kind)
          ) {
            kind =
              part.kind === "thinking" ? "reasoning_message" : "text_message";
            content.role = ["media", "text", "attachment"].includes(part.kind)
              ? "user"
              : part.kind;
            content.citations = part.citations;
          } else if (
            ["tool_call", "tool_result", "retry"].includes(part.kind)
          ) {
            kind = "tool_call";
            Object.assign(content, {
              toolCallId: part.tool_call_id,
              toolCallName: part.tool_name,
              provider: part.provider,
              acp: part.metadata?.acp,
              truncated: part.value_omitted,
            });
            if (part.kind === "tool_call") content.arguments = part.value;
            else
              Object.assign(content, {
                value: part.value,
                result_parts: part.content_parts,
                retry: part.kind === "retry",
                outcome: part.outcome,
                tool_images: part.tool_images,
                mcp_apps: part.mcp_apps,
              });
          } else
            Object.assign(content, {
              type: "LEGACY_PART",
              value: part.value,
              app_card: part.app_card,
            });
          return {
            id,
            kind,
            state: "completed",
            ordinal: offset(entry.position)! + index,
            started_at: entry.timestamp ?? "2026-01-01T00:00:00Z",
            first_stream_id: "0-0",
            last_stream_id: "0-0",
            content,
          };
        }),
      ),
    turns: (page.turns ?? []).map((turn) => ({
      ...turn,
      input_ordinal: offset(turn.input_position),
      end_ordinal: offset(turn.end_position),
      output_ordinal: offset(turn.output_position),
      final_ordinal: offset(turn.final_position),
    })),
  };
}

export function displayItem(
  id: string,
  ordinal: number,
  kind: Schema<"Item">["kind"],
  content: Schema<"Item">["content"],
): Schema<"Item"> {
  return {
    id,
    ordinal,
    kind,
    content,
    state: "completed",
    started_at: "2026-01-01T00:00:00Z",
    first_stream_id: "0-0",
    last_stream_id: "0-0",
  };
}
