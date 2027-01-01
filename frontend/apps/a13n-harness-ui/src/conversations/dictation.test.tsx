// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Dictation } from "./dictation";
import { TransportContext } from "../transport/context";
import type { Transport } from "../transport/client";
import {
  recordAudio,
  recordChunkedAudio,
  type SpeechWindowUpdate,
} from "./dictation-audio";
import { i18n } from "../i18n";
vi.mock("./dictation-audio", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./dictation-audio")>()),
  recordAudio: vi.fn(),
  recordChunkedAudio: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
it("retries with the original audio and reading context and inserts the response once", async () => {
  await i18n.changeLanguage("en");
  const finish = vi.fn(async () => new Blob(["sample"]));
  vi.mocked(recordAudio).mockResolvedValue(finish);
  const post = vi
    .fn()
    .mockRejectedValueOnce(new Error("Unavailable"))
    .mockResolvedValueOnce({ data: { text: "Run Pyright." } });
  const transport = { client: { POST: post } } as unknown as Transport;
  const insert = vi.fn(),
    onActive = vi.fn(),
    reader = document.createElement("div");
  reader.innerHTML = '<p data-reply-source="reply">Check Pyright now</p>';
  let focus = ["/private/typing.diff", "代码.ts"];
  render(
    <TransportContext value={transport}>
      <Dictation
        target={{
          title: "Type check",
          projectId: "project-one",
          reader: { current: reader },
          words: 4,
        }}
        quote={{ source: "reply", start: 6, text: "Pyright", raw: "Pyright" }}
        captureDraft={() => ({
          draft: { before: "Run ", selected: "Mypy", after: " now" },
          insert,
        })}
        readFocusNames={() => focus}
        onActive={onActive}
      />
    </TransportContext>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  focus = ["Changed after the microphone started"];
  fireEvent.click(
    await screen.findByRole("button", { name: "Stop recording" }),
  );
  const retry = await screen.findByRole("button", { name: "Retry" });
  reader.textContent = "Different chat text";
  expect(insert).not.toHaveBeenCalled();
  fireEvent.click(retry);
  await waitFor(() =>
    expect(insert).toHaveBeenCalledExactlyOnceWith("Run Pyright.", true),
  );
  expect(post.mock.calls[0][1].body.context).toContain(
    "Selected assistant text: Pyright",
  );
  expect(post.mock.calls[0][1].body).toMatchObject({
    project_id: "project-one",
    focus_names: ["typing.diff", "代码.ts"],
  });
  expect(post.mock.calls[1][1].body).toEqual(post.mock.calls[0][1].body);
  expect(recordAudio).toHaveBeenCalledTimes(1);
  expect(finish).toHaveBeenCalledTimes(1);
});

function setup(
  post: ReturnType<typeof vi.fn>,
  insert = vi.fn(),
  streaming = false,
) {
  vi.mocked(recordAudio).mockResolvedValue(
    vi.fn(async () => new Blob(["sample"])),
  );
  const onActive = vi.fn();
  const view = render(
    <TransportContext
      value={{ client: { POST: post } } as unknown as Transport}
    >
      <Dictation
        target={{ words: 4, streaming }}
        onActive={onActive}
        captureDraft={() => ({
          draft: { before: "Please ", selected: "old", after: "." },
          insert,
        })}
      />
    </TransportContext>,
  );
  return { ...view, insert, onActive };
}
async function record() {
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Stop recording" }),
  );
}

it("sends distinct audio and delivers each result in two consecutive recordings", async () => {
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "First fragment" } })
    .mockResolvedValueOnce({ data: { text: "Second fragment" } });
  const { insert } = setup(post);
  vi.mocked(recordAudio)
    .mockResolvedValueOnce(async () => new Blob(["first WAV"]))
    .mockResolvedValueOnce(async () => new Blob(["second WAV"]));

  await record();
  await waitFor(() =>
    expect(insert).toHaveBeenNthCalledWith(1, "First fragment", true),
  );
  await record();
  await waitFor(() =>
    expect(insert).toHaveBeenNthCalledWith(2, "Second fragment", true),
  );

  expect(insert).toHaveBeenCalledTimes(2);
  expect(post).toHaveBeenCalledTimes(2);
  expect(post.mock.calls.map(([, { body }]) => atob(body.audio))).toEqual([
    "first WAV",
    "second WAV",
  ]);
  expect(post.mock.calls[0][1].signal).not.toBe(post.mock.calls[1][1].signal);
});

it("cancellation ignores a late server response", async () => {
  let resolve!: (value: unknown) => void;
  const { insert } = setup(
    vi.fn(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    ),
  );
  await record();
  await waitFor(() => expect(resolve).toBeTypeOf("function"));
  fireEvent.click(screen.getByRole("button", { name: "Cancel voice input" }));
  resolve({ data: { text: "late" } });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Voice input" })).toBeTruthy(),
  );
  expect(insert).not.toHaveBeenCalled();
});
it("unmount aborts the request and never inserts", async () => {
  let signal: AbortSignal | undefined;
  let resolve!: (value: unknown) => void;
  const { unmount, insert } = setup(
    vi.fn((_, options) => {
      signal = options.signal;
      return new Promise((done) => {
        resolve = done;
      });
    }),
  );
  await record();
  await waitFor(() => expect(signal).toBeDefined());
  unmount();
  expect(signal!.aborted).toBe(true);
  resolve({ data: { text: "late" } });
  expect(insert).not.toHaveBeenCalled();
});

it.each(["permission", "recording"])(
  "aborts %s on hide without uploading or restarting",
  async (stage) => {
    const visibility = vi
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue("visible");
    const post = vi.fn();
    setup(post);
    let accept!: (stop: () => Promise<Blob>) => void;
    const stop = vi.fn(async () => new Blob(["sample"]));
    vi.mocked(recordAudio).mockReturnValueOnce(
      new Promise((resolve) => {
        accept = resolve;
      }),
    );
    try {
      fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
      const signal = vi.mocked(recordAudio).mock.calls.at(-1)![0];
      if (stage === "recording") {
        accept(stop);
        await screen.findByRole("button", { name: "Stop recording" });
      }
      visibility.mockReturnValue("hidden");
      fireEvent(document, new Event("visibilitychange"));
      expect(signal.aborted).toBe(true);
      accept(stop);
      visibility.mockReturnValue("visible");
      fireEvent(document, new Event("visibilitychange"));
      expect(
        await screen.findByRole("button", { name: "Voice input" }),
      ).toBeTruthy();
      expect(stop).not.toHaveBeenCalled();
      expect(post).not.toHaveBeenCalled();
    } finally {
      visibility.mockRestore();
    }
  },
);

it("cleans up if the mic opens after visibility changes but before its event", async () => {
  const visibility = vi
    .spyOn(document, "visibilityState", "get")
    .mockReturnValue("visible");
  const post = vi.fn();
  setup(post);
  let grant!: (stop: () => Promise<Blob>) => void;
  const stop = vi.fn(async () => new Blob(["sample"]));
  vi.mocked(recordAudio).mockReturnValueOnce(
    new Promise((resolve) => {
      grant = resolve;
    }),
  );
  try {
    fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
    const signal = vi.mocked(recordAudio).mock.calls.at(-1)![0];
    visibility.mockReturnValue("hidden");
    grant(stop);
    await screen.findByRole("button", { name: "Voice input" });
    expect(signal.aborted).toBe(true);
    expect(stop).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
  } finally {
    visibility.mockRestore();
  }
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

type Reply = { data: { text: string } };

function chunked(
  post: ReturnType<typeof vi.fn>,
  tail?: string | SpeechWindowUpdate,
  flushReady?: Promise<void>,
) {
  let emit!: (event: SpeechWindowUpdate) => void;
  let id = 0;
  const stop = vi.fn(async () => {
    if (flushReady) await flushReady;
    if (typeof tail === "string")
      emit({ id, audio: new Blob([tail]), final: true });
    else if (tail) emit(tail);
    return undefined;
  });
  vi.mocked(recordChunkedAudio).mockImplementation(
    async (_signal, _level, _error, flush) => {
      emit = flush;
      return stop;
    },
  );
  return {
    ...setup(post, vi.fn(), true),
    stop,
    speak: (...pieces: (string | Blob | SpeechWindowUpdate)[]) =>
      act(() => {
        for (const piece of pieces) {
          if (typeof piece === "string" || piece instanceof Blob)
            emit({
              id: id++,
              audio: typeof piece === "string" ? new Blob([piece]) : piece,
              final: true,
            });
          else emit(piece);
        }
      }),
  };
}

it("uses the existing one-shot endpoint for a short Codex recording", async () => {
  const post = vi
    .fn()
    .mockResolvedValue({ data: { text: "A short transcript." } });
  const { insert } = setup(post, vi.fn(), true);
  vi.mocked(recordChunkedAudio).mockResolvedValueOnce(
    async () => new Blob(["short"]),
  );
  await record();
  await waitFor(() =>
    expect(insert).toHaveBeenCalledExactlyOnceWith("A short transcript.", true),
  );
  expect(
    post.mock.calls.map(([route, { body }]) => [route, atob(body.audio)]),
  ).toEqual([["/api/dictation", "short"]]);
  expect(recordAudio).not.toHaveBeenCalled();
});

it("keeps confirmed text while Stop replaces a stale preview, then allows using the raw transcript", async () => {
  const final = deferred<Reply>();
  const polish = deferred<Reply>();
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "First draft." } })
    .mockImplementationOnce(
      (_route: string, { signal }: { signal: AbortSignal }) =>
        new Promise<Reply>((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(signal.reason), {
            once: true,
          });
        }),
    )
    .mockReturnValueOnce(final.promise)
    .mockReturnValueOnce(polish.promise);
  const { insert, speak, stop } = chunked(post, {
    id: 0,
    audio: new Blob(["first and complete tail"]),
    final: true,
  });
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  await screen.findByRole("button", { name: "Stop recording" });
  expect(screen.queryByRole("log")).toBeNull();
  expect(screen.getByRole("status").textContent).toBe("Listening…");
  speak({ id: 0, audio: new Blob(["first"]), final: false });
  await screen.findByText("First draft.");
  const preview = screen.getByRole("log", { name: "Live transcript" });
  speak({ id: 0, audio: new Blob(["first and partial tail"]), final: false });
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(screen.getByRole("status", { name: "Transcribing…" })).toBeTruthy();
  const staleSignal = post.mock.calls[1][1].signal as AbortSignal;
  expect(preview.textContent).toBe("First draft.");
  expect(staleSignal.aborted).toBe(false);
  preview.focus();
  expect(fireEvent.keyDown(preview, { key: "Enter", isComposing: true })).toBe(
    true,
  );
  expect(stop).not.toHaveBeenCalled();
  await userEvent.setup().keyboard("{Enter}");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(3));
  expect(stop).toHaveBeenCalledOnce();
  expect(staleSignal.aborted).toBe(true);
  const [route, options] = post.mock.calls[2];
  expect(route).toBe("/api/dictation/chunk");
  expect(atob(options.body.audio)).toBe("first and complete tail");
  expect(options.signal.aborted).toBe(false);
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  expect(preview.textContent).toBe("First draft.");
  const expected = "First and tail.";
  await act(async () => final.resolve({ data: { text: expected } }));
  const rawButton = await screen.findByRole("button", { name: "Use raw" });
  expect(screen.getByRole("status", { name: "Transcribing…" })).toBeTruthy();
  expect(preview.textContent).toBe(expected);
  expect(post.mock.calls[3][0]).toBe("/api/dictation/finalize");
  expect(post.mock.calls[3][1].body).toMatchObject({
    transcript: expected,
    draft: { selected: "old" },
  });
  const signal = post.mock.calls[3][1].signal as AbortSignal;
  fireEvent.click(rawButton);
  expect(signal.aborted).toBe(true);
  expect(insert).toHaveBeenCalledExactlyOnceWith(expected, true);
  await act(async () => polish.resolve({ data: { text: "Late cleanup" } }));
  expect(insert).toHaveBeenCalledTimes(1);
});

it("reuses the paused preview on Stop and inserts it with a notice when finalization fails", async () => {
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "Raw segment." } })
    .mockRejectedValueOnce(new Error("Unavailable"));
  const { insert, speak } = chunked(post, { id: 0, final: true });
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  const stop = await screen.findByRole("button", { name: "Stop recording" });
  speak({ id: 0, audio: new Blob(["first"]), final: false });
  await screen.findByText("Raw segment.");
  fireEvent.click(stop);
  expect(
    await screen.findByText(
      "Cleanup unavailable; using the original transcript.",
    ),
  ).toBeTruthy();
  expect(insert).toHaveBeenCalledExactlyOnceWith("Raw segment.", true);
  expect(post.mock.calls.map(([route]) => route)).toEqual([
    "/api/dictation/chunk",
    "/api/dictation/finalize",
  ]);
});

it("cancels live preview with Escape and ignores an outstanding chunk", async () => {
  const late = deferred<Reply>();
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "A preview" } })
    .mockReturnValueOnce(late.promise);
  const { insert, speak } = chunked(post);
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  await screen.findByRole("button", { name: "Stop recording" });
  speak("first", "second");
  await screen.findByText("A preview");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(fireEvent.keyDown(document.activeElement!, { key: "Escape" })).toBe(
    false,
  );
  expect(screen.queryByRole("log")).toBeNull();
  expect(post.mock.calls[1][1].signal.aborted).toBe(true);
  await act(async () => late.resolve({ data: { text: "Late audio" } }));
  expect(post).toHaveBeenCalledTimes(2);
  expect(insert).not.toHaveBeenCalled();
});

it("activates the focused Cancel button with Enter without stopping or inserting", async () => {
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "Never inserted." } });
  const { insert, speak, stop } = chunked(post);
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  await screen.findByRole("button", { name: "Stop recording" });
  speak("first");
  await screen.findByText("Never inserted.");
  const [signal] = vi.mocked(recordChunkedAudio).mock.calls[0];
  screen.getByRole("button", { name: "Cancel voice input" }).focus();
  await userEvent.setup().keyboard("{Enter}");
  expect(screen.getByRole("button", { name: "Voice input" })).toBeTruthy();
  expect(stop).not.toHaveBeenCalled();
  expect(signal.aborted).toBe(true);
  expect(post).toHaveBeenCalledOnce();
  expect(insert).not.toHaveBeenCalled();
});

it("keeps the preview and waits for the tail when the page hides during Stop", async () => {
  const visibility = vi
    .spyOn(document, "visibilityState", "get")
    .mockReturnValue("visible");
  const flush = deferred<void>();
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "First." } })
    .mockResolvedValueOnce({ data: { text: "Tail." } })
    .mockResolvedValueOnce({ data: { text: "First and tail." } });
  const { insert, speak, stop } = chunked(post, "tail", flush.promise);
  try {
    fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
    await screen.findByRole("button", { name: "Stop recording" });
    speak("first");
    await screen.findByText("First.");
    expect(fireEvent.keyDown(document.activeElement!, { key: "Enter" })).toBe(
      false,
    );
    expect(stop).toHaveBeenCalledOnce();
    visibility.mockReturnValue("hidden");
    fireEvent(document, new Event("visibilitychange"));
    expect(screen.getByRole("log").textContent).toBe("First.");
    expect(post.mock.calls[0][1].signal.aborted).toBe(false);
    expect(post).toHaveBeenCalledOnce();
    await act(async () => flush.resolve());
    await waitFor(() =>
      expect(insert).toHaveBeenCalledExactlyOnceWith("First and tail.", true),
    );
    expect(post.mock.calls[2][1].body.transcript).toBe("First. Tail.");
  } finally {
    visibility.mockRestore();
  }
});

it("stops capture at the unacknowledged audio limit and auto-drains buffered clips", async () => {
  const recovered = deferred<Reply>();
  const post = vi
    .fn(
      (
        route: string,
        _options: { body: { audio?: string; transcript?: string } },
      ) =>
        route === "/api/dictation/finalize"
          ? Promise.resolve({ data: { text: "Recovered transcript." } })
          : recovered.promise,
    )
    .mockResolvedValueOnce({ data: { text: "First." } })
    .mockRejectedValueOnce(new Error("Network unavailable"));
  const { insert, speak, stop } = chunked(post, "dropped tail");
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  await screen.findByRole("button", { name: "Stop recording" });
  speak(new Blob([new Uint8Array(1_500_000).fill(1)]));
  await screen.findByText("First.");
  const wav = new Blob([new Uint8Array(1_500_000)]);
  speak(wav);
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  // Still recording: failed clip stays buffered without showing a manual Retry button.
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  speak(wav, wav, wav, wav, wav, wav, "later audio");
  const warning =
    "Recording stopped: too much audio was waiting to be transcribed.";
  expect(screen.getByText(warning)).toBeTruthy();
  expect(stop).toHaveBeenCalledOnce();
  expect(screen.queryByRole("button", { name: "Stop recording" })).toBeNull();
  expect(screen.getByRole("log").textContent).toBe("First.");
  expect(insert).not.toHaveBeenCalled();
  // Drain immediately wakes the buffered failed clip alongside the queued ones.
  await act(async () => recovered.resolve({ data: { text: "Recovered." } }));
  await waitFor(() =>
    expect(insert).toHaveBeenCalledExactlyOnceWith(
      "Recovered transcript.",
      true,
    ),
  );
  expect(post).toHaveBeenCalledTimes(9);
  expect(post.mock.calls[8][1].body.transcript).toBe(
    `First.${" Recovered.".repeat(6)}`,
  );
  expect(screen.getByText(warning)).toBeTruthy();
});

it("pauses live preview auto-scroll when the user scrolls up and resumes near bottom", async () => {
  const first = deferred<Reply>();
  const second = deferred<Reply>();
  const third = deferred<Reply>();
  const post = vi
    .fn()
    .mockReturnValueOnce(first.promise)
    .mockReturnValueOnce(second.promise)
    .mockReturnValueOnce(third.promise);
  const { speak } = chunked(post);
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  await screen.findByRole("button", { name: "Stop recording" });
  speak("one");
  await act(async () => first.resolve({ data: { text: "First segment." } }));
  const log = await screen.findByRole("log", { name: "Live transcript" });
  let height = 300;
  Object.defineProperty(log, "clientHeight", {
    configurable: true,
    get: () => 100,
  });
  Object.defineProperty(log, "scrollHeight", {
    configurable: true,
    get: () => height,
  });
  log.scrollTop = 40;
  fireEvent.scroll(log);
  height = 420;
  speak("two");
  await act(async () => second.resolve({ data: { text: "Second segment." } }));
  await waitFor(() => expect(log.textContent).toContain("Second segment."));
  expect(log.scrollTop).toBe(40);
  log.scrollTop = 310;
  fireEvent.scroll(log);
  height = 540;
  speak("three");
  await act(async () => third.resolve({ data: { text: "Third segment." } }));
  await waitFor(() => expect(log.textContent).toContain("Third segment."));
  expect(log.scrollTop).toBe(540);
});

it("cancels on a single Escape even when the transcribing status tooltip is focused", async () => {
  const polish = deferred<Reply>();
  const post = vi
    .fn()
    .mockResolvedValueOnce({ data: { text: "Segment." } })
    .mockReturnValueOnce(polish.promise);
  const { insert, speak } = chunked(post);
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  const stop = await screen.findByRole("button", { name: "Stop recording" });
  speak("one");
  await screen.findByText("Segment.");
  fireEvent.click(stop);
  const status = await screen.findByRole("status", { name: "Transcribing…" });
  const user = userEvent.setup();
  act(() => status.focus());
  await user.keyboard("{Escape}");
  expect(screen.getByRole("button", { name: "Voice input" })).toBeTruthy();
  await act(async () => polish.resolve({ data: { text: "Late." } }));
  expect(insert).not.toHaveBeenCalled();
});

it("keeps focus inside the dictation panel when the status badge unmounts across phase transitions", async () => {
  const grant = deferred<() => Promise<Blob>>();
  const stop = vi.fn(async () => new Blob(["sample"]));
  vi.mocked(recordAudio).mockReturnValueOnce(grant.promise);
  const post = vi.fn().mockRejectedValueOnce(new Error("Unavailable"));
  const { insert } = setup(post);
  fireEvent.click(screen.getByRole("button", { name: "Voice input" }));
  const badge = document.querySelector<HTMLElement>(
    '[data-dictation-active] [aria-label="Opening microphone…"]',
  )!;
  expect(badge).toBeTruthy();
  act(() => badge.focus());
  expect(document.activeElement).toBe(badge);
  await act(async () => grant.resolve(stop));
  await screen.findByRole("button", { name: "Stop recording" });
  const panel = document.querySelector<HTMLElement>("[data-dictation-active]")!;
  expect(panel.contains(document.activeElement)).toBe(true);
  // Enter still stops recording without dropping focus to body.
  await userEvent.setup().keyboard("{Enter}");
  await screen.findByRole("button", { name: "Retry" });
  expect(panel.contains(document.activeElement)).toBe(true);
  expect(insert).not.toHaveBeenCalled();
});
