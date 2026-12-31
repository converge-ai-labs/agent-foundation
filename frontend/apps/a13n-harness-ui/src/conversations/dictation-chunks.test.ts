import { expect, it } from "vitest";
import { dictationChunks, type ChunkPreview } from "./dictation-chunks";

it.each([
  [
    ["First phrase.", " ", "Then the second."],
    "First phrase. Then the second.",
  ],
  [["你好", "世界。", "次は", "日本語です。"], "你好世界。次は日本語です。"],
  [
    ["Use", "Codex", "继续", "with the draft", "。"],
    "Use Codex继续with the draft。",
  ],
  [["한국어", "띄어쓰기"], "한국어 띄어쓰기"],
])(
  "joins %j without adding spaces at Chinese or Japanese boundaries",
  async (segments, expected) => {
    let done!: (text: string) => void;
    const delivered = new Promise<string>((resolve) => (done = resolve));
    let request = 0;
    const queue = dictationChunks(
      new AbortController().signal,
      async () => segments[request++],
      ({ text, busy }: ChunkPreview) => {
        if (!busy) done(text);
      },
    );
    for (const _ of segments) queue.add(new Blob());
    expect(await delivered).toBe(expected);
  },
);
