import { expect, it, vi } from "vitest";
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

it("buffers and retries failed segments automatically while recording without surfacing failed state", async () => {
  vi.useFakeTimers();
  try {
    const snapshots: ChunkPreview[] = [];
    let attempts = 0;
    const queue = dictationChunks(
      new AbortController().signal,
      async () => {
        attempts++;
        if (attempts < 3) throw new Error("Transient 429");
        return "Recovered.";
      },
      (preview) => snapshots.push(preview),
    );
    queue.add(new Blob(["clip"]));
    await vi.advanceTimersByTimeAsync(0);
    expect(attempts).toBe(1);
    expect(snapshots.at(-1)).toEqual({ text: "", busy: true, failed: false });

    await vi.advanceTimersByTimeAsync(800);
    expect(attempts).toBe(2);
    expect(snapshots.at(-1)).toEqual({ text: "", busy: true, failed: false });

    await vi.advanceTimersByTimeAsync(1600);
    expect(attempts).toBe(3);
    expect(snapshots.at(-1)).toEqual({
      text: "Recovered.",
      busy: false,
      failed: false,
    });
  } finally {
    vi.useRealTimers();
  }
});

it("wakes waiting retries immediately when a sibling segment succeeds or when drained", async () => {
  vi.useFakeTimers();
  try {
    let failFirst = true;
    const calls: string[] = [];
    const queue = dictationChunks(
      new AbortController().signal,
      async (audio) => {
        const label = await audio.text();
        calls.push(label);
        if (label === "one" && failFirst) {
          failFirst = false;
          throw new Error("Temporary error");
        }
        return label === "one" ? "First." : "Second.";
      },
      () => {},
    );
    queue.add(new Blob(["one"]));
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toEqual(["one"]);
    // Next segment succeeds before the 800ms backoff expires and wakes segment 0 immediately.
    queue.add(new Blob(["two"]));
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toEqual(["one", "two", "one"]);
    expect(queue.snapshot()).toEqual({
      text: "First. Second.",
      busy: false,
      failed: false,
    });
  } finally {
    vi.useRealTimers();
  }
});

it("drains waiting retries fast on Stop and surfaces failed only after post-stop retries exhaust", async () => {
  vi.useFakeTimers();
  try {
    let calls = 0;
    const queue = dictationChunks(
      new AbortController().signal,
      async () => {
        calls++;
        throw new Error("Offline");
      },
      () => {},
    );
    queue.add(new Blob(["clip"]));
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toBe(1);
    expect(queue.snapshot().failed).toBe(false);

    // Stop drains immediately, then retries at 600ms and 1500ms before giving up.
    queue.drain();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toBe(2);
    expect(queue.snapshot().failed).toBe(false);

    await vi.advanceTimersByTimeAsync(600);
    expect(calls).toBe(3);
    expect(queue.snapshot().failed).toBe(false);

    await vi.advanceTimersByTimeAsync(1500);
    expect(calls).toBe(4);
    expect(queue.snapshot()).toEqual({ text: "", busy: false, failed: true });
  } finally {
    vi.useRealTimers();
  }
});

it("gives in-flight segments their full post-Stop budget regardless of recording retries", async () => {
  vi.useFakeTimers();
  try {
    let calls = 0;
    let rejectInFlight!: (error: Error) => void;
    const queue = dictationChunks(
      new AbortController().signal,
      async () => {
        calls++;
        if (calls === 3) {
          return new Promise<string>((_resolve, reject) => {
            rejectInFlight = reject;
          });
        }
        throw new Error("Offline");
      },
      () => {},
    );
    queue.add(new Blob(["clip"]));
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(800);
    await vi.advanceTimersByTimeAsync(1600);
    // Third attempt is currently in-flight after 2 recording-phase failures.
    expect(calls).toBe(3);

    queue.drain();
    rejectInFlight(new Error("Offline"));
    await vi.advanceTimersByTimeAsync(0);
    expect(queue.snapshot().failed).toBe(false);

    await vi.advanceTimersByTimeAsync(600);
    expect(calls).toBe(4);
    expect(queue.snapshot().failed).toBe(false);

    await vi.advanceTimersByTimeAsync(1500);
    expect(calls).toBe(5);
    expect(queue.snapshot()).toEqual({ text: "", busy: false, failed: true });
  } finally {
    vi.useRealTimers();
  }
});

it("wakes waiting retries on sibling success after Stop without extending their post-Stop budget", async () => {
  vi.useFakeTimers();
  try {
    let badAttempts = 0;
    const queue = dictationChunks(
      new AbortController().signal,
      async (audio) => {
        const label = await audio.text();
        if (label === "bad") {
          badAttempts++;
          throw new Error("Permanent bad clip");
        }
        return label;
      },
      () => {},
    );
    queue.add(new Blob(["bad"]));
    for (let i = 0; i < 6; i++) queue.add(new Blob([`ok-${i}`]));
    queue.drain();
    await vi.advanceTimersByTimeAsync(5000);
    // 1 initial attempt + 2 post-Stop retries = 3 total, never extended by sibling successes.
    expect(badAttempts).toBe(3);
    expect(queue.snapshot()).toEqual({ text: "", busy: false, failed: true });
  } finally {
    vi.useRealTimers();
  }
});
