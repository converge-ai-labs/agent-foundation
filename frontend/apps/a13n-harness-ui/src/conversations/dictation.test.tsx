// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { Dictation } from "./dictation";
import { TransportContext } from "../transport/context";
import type { Transport } from "../transport/client";
import { recordAudio } from "./dictation-audio";
import { i18n } from "../i18n";
vi.mock("./dictation-audio", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./dictation-audio")>()),
  recordAudio: vi.fn(),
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

function setup(post: ReturnType<typeof vi.fn>, insert = vi.fn()) {
  vi.mocked(recordAudio).mockResolvedValue(
    vi.fn(async () => new Blob(["sample"])),
  );
  const onActive = vi.fn();
  const view = render(
    <TransportContext
      value={{ client: { POST: post } } as unknown as Transport}
    >
      <Dictation
        target={{ words: 4 }}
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
it("waits for the final text and inserts it once without preview or confirmation", async () => {
  let resolve!: (value: unknown) => void;
  const { insert, onActive } = setup(
    vi.fn(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    ),
  );
  await record();
  await waitFor(() => expect(resolve).toBeTypeOf("function"));
  expect(insert).not.toHaveBeenCalled();
  expect(onActive).toHaveBeenLastCalledWith(true);
  resolve({ data: { text: "new speech", warning: "cleanup_failed" } });
  await waitFor(() =>
    expect(insert).toHaveBeenCalledExactlyOnceWith("new speech", true),
  );
  expect(onActive).toHaveBeenLastCalledWith(false);
  expect(screen.queryByText("new speech")).toBeNull();
  expect(screen.getByRole("button", { name: "Voice input" })).toBeTruthy();
  expect(
    screen.getByText("Cleanup unavailable; using the original transcript."),
  ).toBeTruthy();
});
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
