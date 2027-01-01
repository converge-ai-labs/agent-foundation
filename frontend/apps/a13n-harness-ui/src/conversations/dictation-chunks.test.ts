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
    segments.forEach((_, id) =>
      queue.update({ id, audio: new Blob(), final: true }),
    );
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
    queue.update({ id: 0, audio: new Blob(["clip"]), final: true });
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

it("wakes waiting retries immediately when a sibling window succeeds", async () => {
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
    queue.update({ id: 0, audio: new Blob(["one"]), final: true });
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toEqual(["one"]);
    // Next segment succeeds before the 800ms backoff expires and wakes segment 0 immediately.
    queue.update({ id: 1, audio: new Blob(["two"]), final: true });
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
    queue.update({ id: 0, audio: new Blob(["clip"]), final: true });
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
    queue.update({ id: 0, audio: new Blob(["clip"]), final: true });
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
          if (badAttempts < 6) throw new Error("Offline");
          return "Recovered.";
        }
        return label;
      },
      () => {},
    );
    queue.update({ id: 0, audio: new Blob(["bad"]), final: true });
    for (let id = 1; id <= 6; id++)
      queue.update({ id, audio: new Blob([`ok-${id}`]), final: true });
    queue.drain();
    await vi.advanceTimersByTimeAsync(5000);
    // 1 initial attempt + 2 post-Stop retries = 3 total, never extended by sibling successes.
    expect(badAttempts).toBe(3);
    expect(queue.snapshot()).toEqual({ text: "", busy: false, failed: true });
    // Manual retry restores the full automatic budget and reveals later windows after recovery.
    queue.retry();
    await vi.advanceTimersByTimeAsync(2100);
    expect(badAttempts).toBe(6);
    expect(queue.snapshot()).toEqual({
      text: "Recovered. ok-1 ok-2 ok-3 ok-4 ok-5 ok-6",
      busy: false,
      failed: false,
    });
  } finally {
    vi.useRealTimers();
  }
});

it("coalesces updates during an upload and retains confirmed text until a replacement succeeds", async () => {
  const first = new Blob(["first"]);
  const second = new Blob(["first and second"]);
  const latest = new Blob(["first through fourth"]);
  let resolveSecond!: (text: string) => void;
  const upload = vi
    .fn<(audio: Blob, signal: AbortSignal) => Promise<string>>()
    .mockResolvedValueOnce("An early preview.")
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSecond = resolve;
        }),
    )
    .mockResolvedValueOnce("A refined preview.");
  const queue = dictationChunks(new AbortController().signal, upload, vi.fn());
  queue.update({ id: 0, audio: first, final: false });
  await vi.waitFor(() =>
    expect(queue.snapshot().text).toBe("An early preview."),
  );
  queue.update({ id: 0, audio: second, final: false });
  queue.update({ id: 0, audio: new Blob(["obsolete third"]), final: false });
  queue.update({ id: 0, audio: latest, final: false });
  expect(upload.mock.calls.map(([audio]) => audio)).toEqual([first, second]);
  expect(queue.snapshot()).toEqual({
    text: "An early preview.",
    busy: true,
    failed: false,
  });
  resolveSecond("An intermediate preview.");
  await vi.waitFor(() =>
    expect(queue.snapshot()).toEqual({
      text: "A refined preview.",
      busy: false,
      failed: false,
    }),
  );
  expect(upload.mock.calls.map(([audio]) => audio)).toEqual([
    first,
    second,
    latest,
  ]);
});

it("upgrades a failed request to the latest WAV and preserves the waiting timer on further updates", async () => {
  vi.useFakeTimers();
  try {
    const first = new Blob(["first"]);
    const second = new Blob(["first and second"]);
    const latest = new Blob(["first through third"]);
    let reject!: (reason: Error) => void;
    const upload = vi
      .fn<(audio: Blob, signal: AbortSignal) => Promise<string>>()
      .mockImplementationOnce(
        () =>
          new Promise((_resolve, fail) => {
            reject = fail;
          }),
      )
      .mockRejectedValueOnce(new Error("Still offline"))
      .mockResolvedValueOnce("Recovered.");
    const queue = dictationChunks(
      new AbortController().signal,
      upload,
      vi.fn(),
    );
    queue.update({ id: 0, audio: first, final: false });
    queue.update({ id: 0, audio: second, final: false });
    reject(new Error("Offline"));
    await vi.advanceTimersByTimeAsync(800);
    expect(upload.mock.calls.map(([audio]) => audio)).toEqual([first, second]);
    await vi.advanceTimersByTimeAsync(400);
    queue.update({ id: 0, audio: latest, final: false });
    await vi.advanceTimersByTimeAsync(1199);
    expect(upload).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(upload.mock.calls.map(([audio]) => audio)).toEqual([
      first,
      second,
      latest,
    ]);
    expect(queue.snapshot()).toEqual({
      text: "Recovered.",
      busy: false,
      failed: false,
    });
  } finally {
    vi.useRealTimers();
  }
});

it.each(["seal", "Stop", "Stop without newer audio"])(
  "%s only preempts a preview if the same window has newer audio",
  async (transition) => {
    const preview = new Blob(["preview"]);
    const latest = new Blob(["complete recording"]);
    const session = new AbortController();
    let resolvePreview!: (text: string) => void;
    const upload = vi
      .fn<(audio: Blob, signal: AbortSignal) => Promise<string>>()
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolvePreview = resolve;
          }),
      )
      .mockResolvedValueOnce("Final transcript.");
    const seen: string[] = [];
    const retryDelay = vi.fn(() => 800);
    const queue = dictationChunks(
      session.signal,
      upload,
      ({ text }) => seen.push(text),
      { retryDelay },
    );
    queue.update({ id: 0, audio: preview, final: false });
    const attemptSignal = upload.mock.calls[0][1];
    const superseded = transition !== "Stop without newer audio";
    if (transition === "seal")
      queue.update({ id: 0, audio: latest, final: true });
    else {
      if (superseded) queue.update({ id: 0, audio: latest, final: false });
      else queue.update({ id: 0, final: true });
      queue.drain();
    }
    expect(attemptSignal.aborted).toBe(superseded);
    expect(session.signal.aborted).toBe(false);
    expect(upload).toHaveBeenCalledOnce();
    resolvePreview("Preview transcript.");
    await vi.waitFor(() =>
      expect(queue.snapshot()).toEqual({
        text: superseded ? "Final transcript." : "Preview transcript.",
        busy: false,
        failed: false,
      }),
    );
    expect(upload.mock.calls.map(([audio]) => audio)).toEqual(
      superseded ? [preview, latest] : [preview],
    );
    expect(seen.includes("Preview transcript.")).toBe(!superseded);
    expect(retryDelay).not.toHaveBeenCalled();
  },
);

it("enforces the retained audio cap after substituting the latest pending WAV", async () => {
  const size = (mib: number, extra = 0) =>
    new Blob([new Uint8Array(mib * 1024 * 1024 + extra)]);
  const first = size(4);
  const latest = size(6);
  let resolveFirst!: (text: string) => void;
  const upload = vi
    .fn<(audio: Blob, signal: AbortSignal) => Promise<string>>()
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        }),
    )
    .mockResolvedValueOnce("Latest.");
  const queue = dictationChunks(new AbortController().signal, upload, vi.fn());
  expect(queue.update({ id: 0, audio: first, final: false })).toBe(true);
  expect(queue.update({ id: 0, audio: size(5), final: false })).toBe(true);
  expect(queue.update({ id: 0, audio: latest, final: false })).toBe(true);
  expect(queue.update({ id: 0, audio: size(6, 1), final: true })).toBe(false);
  expect(queue.update({ id: 1, audio: size(0, 1), final: false })).toBe(false);
  expect(upload.mock.calls[0][1].aborted).toBe(false);
  resolveFirst("First.");
  await vi.waitFor(() => expect(queue.snapshot().text).toBe("Latest."));
  expect(upload.mock.calls.map(([audio]) => audio)).toEqual([first, latest]);
});
