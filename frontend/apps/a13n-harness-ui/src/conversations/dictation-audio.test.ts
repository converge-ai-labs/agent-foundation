import { afterEach, expect, it, vi } from "vitest";
import {
  recordAudio,
  speechChunks,
  type SpeechWindowUpdate,
} from "./dictation-audio";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function audioFixture() {
  const track = { stop: vi.fn() };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  const microphone = vi.fn(async () => stream);
  const close = vi.fn(async () => {});
  const port = {
    postMessage: vi.fn(),
    onmessage: null as ((event: { data: ArrayBuffer | null }) => void) | null,
  };
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: microphone } });
  vi.stubGlobal(
    "AudioContext",
    class {
      sampleRate = 16000;
      close = close;
      resume = async () => {};
      audioWorklet = { addModule: async () => {} };
      createMediaStreamSource() {
        return { connect() {}, disconnect() {} };
      }
    },
  );
  vi.stubGlobal(
    "AudioWorkletNode",
    class {
      port = port;
      connect() {}
      disconnect() {}
    },
  );
  return { track, stream, microphone, close, port };
}

it("stops a mic granted after the recording was canceled without opening audio", async () => {
  const { microphone, stream, track, close } = audioFixture();
  let resolve!: (value: typeof stream) => void;
  const grant = new Promise<typeof stream>((done) => {
    resolve = done;
  });
  microphone.mockReturnValueOnce(grant);
  const controller = new AbortController();
  const recorder = recordAudio(controller.signal, vi.fn(), vi.fn());
  controller.abort();
  resolve(stream);
  await expect(recorder).rejects.toMatchObject({ name: "AbortError" });
  expect(track.stop).toHaveBeenCalledOnce();
  expect(close).not.toHaveBeenCalled();
});

it("closes the mic and AudioContext immediately on abort", async () => {
  const { track, close, port } = audioFixture();
  const controller = new AbortController();
  await recordAudio(controller.signal, vi.fn(), vi.fn());
  controller.abort();
  expect(track.stop).toHaveBeenCalled();
  expect(close).toHaveBeenCalledOnce();
  expect(port.postMessage).not.toHaveBeenCalled();
});

it("writes only the current session's PCM, including its final partial batch", async () => {
  async function record(samples: number[]) {
    const { port, track, close } = audioFixture();
    const stop = await recordAudio(
      new AbortController().signal,
      vi.fn(),
      vi.fn(),
    );
    const completed = stop();
    port.onmessage!({ data: Int16Array.from(samples.slice(0, 2)).buffer });
    port.onmessage!({ data: Int16Array.from(samples.slice(2)).buffer });
    port.onmessage!({ data: null });
    const wav = await (await completed).arrayBuffer();
    expect(track.stop).toHaveBeenCalled();
    expect(close).toHaveBeenCalledOnce();
    expect(port.onmessage).toBeNull();
    const view = new DataView(wav);
    expect(view.getUint32(40, true)).toBe(samples.length * 2);
    return Array.from({ length: (wav.byteLength - 44) / 2 }, (_, i) =>
      view.getInt16(44 + i * 2, true),
    );
  }

  expect(await record([250, 510, 1200])).toEqual([250, 510, 1200]);
  expect(await record([-70, -80, -90])).toEqual([-70, -80, -90]);
});

it("releases audio if a worklet does not acknowledge Stop", async () => {
  vi.useFakeTimers();
  const { track, close, port } = audioFixture();
  const stop = await recordAudio(
    new AbortController().signal,
    vi.fn(),
    vi.fn(),
  );
  const completed = expect(stop()).rejects.toThrow(
    "Recording could not finish",
  );
  expect(port.postMessage).toHaveBeenCalledWith("stop");
  await vi.advanceTimersByTimeAsync(2000);
  await completed;
  expect(track.stop).toHaveBeenCalled();
  expect(close).toHaveBeenCalledOnce();
});

function pcm(value: number, samples = 1024) {
  return new Int16Array(samples).fill(value).buffer;
}

async function readWav(blob: Blob) {
  const buffer = await blob.arrayBuffer();
  const header = new DataView(buffer);
  expect(header.getUint32(24, true)).toBe(16_000);
  expect(header.getUint32(40, true)).toBe(buffer.byteLength - 44);
  return new Int16Array(buffer, 44);
}

it("keeps cumulative speech across pauses with pre-roll and trailing padding", async () => {
  const updates: SpeechWindowUpdate[] = [];
  const capture = speechChunks(16_000, (update) => updates.push(update));
  for (let i = 0; i < 8; i++) capture.push(pcm(80 + i), 0.003);
  for (let i = 0; i < 25; i++) capture.push(pcm(1200), 0.04);
  for (let i = 0; i < 10; i++) capture.push(pcm(40), 0.001);
  expect(updates).toHaveLength(0);
  capture.push(pcm(40), 0.001);
  expect(updates).toHaveLength(1);
  expect(updates[0]).toMatchObject({ id: 0, final: false });
  const first = await readWav(updates[0].audio!);
  expect(first.length).toBe(1024 * (4 + 25 + 3));
  expect(first[0]).toBe(84);
  expect(first[1024 * 4]).toBe(1200);
  expect(first.at(-1)).toBe(40);
  capture.push(pcm(-1500, 240), 0.05);
  expect(capture.finish()).toBeUndefined();
  expect(updates).toHaveLength(2);
  expect(updates[1]).toMatchObject({ id: 0, final: true });
  const last = await readWav(updates[1].audio!);
  expect(last.length).toBe(first.length + 4 * 1024 + 240);
  expect(first.every((sample, i) => sample === last[i])).toBe(true);
  expect(last.at(-1)).toBe(-1500);
});

it("returns one WAV for short speech and never emits chunks for adapted background noise", async () => {
  const emit = vi.fn();
  const quiet = speechChunks(16_000, emit);
  for (const rms of [0.004, 0.006, 0.009, 0.013]) {
    for (let i = 0; i < 32; i++) quiet.push(pcm(Math.round(rms * 32768)), rms);
  }
  expect(() => quiet.finish()).toThrow("No sound recorded");
  const capture = speechChunks(16_000, emit);
  capture.push(pcm(1500, 243), 0.05);
  const oneShot = await readWav(capture.finish()!);
  expect(oneShot.length).toBe(243);
  expect(emit).not.toHaveBeenCalled();
});

it("seals the last preview without uploading again when stopped at a pause", () => {
  const emit = vi.fn();
  const capture = speechChunks(16_000, emit);
  for (let i = 0; i < 25; i++) capture.push(pcm(1200), 0.04);
  for (let i = 0; i < 14; i++) capture.push(pcm(40), 0.001);
  expect(capture.finish()).toBeUndefined();
  expect(emit.mock.calls).toEqual([
    [{ id: 0, audio: expect.any(Blob), final: false }],
    [{ id: 0, final: true }],
  ]);
});

it.each([
  { speechFrames: 125, sealsOnPause: false },
  { speechFrames: 500, sealsOnPause: true },
])(
  "keeps the latest periodic preview when only silence follows ($speechFrames frames)",
  ({ speechFrames, sealsOnPause }) => {
    const updates: SpeechWindowUpdate[] = [];
    const capture = speechChunks(16_000, (update) => updates.push(update));
    const voice = pcm(1500);
    for (let i = 0; i < speechFrames; i++)
      capture.push(voice, i % 3 ? 0.05 : 0.15);
    expect(updates.at(-1)).toMatchObject({ id: 0, final: false });
    expect(updates.at(-1)?.audio?.size).toBe(44 + speechFrames * 2048);
    const quiet = pcm(0);
    for (let i = 0; i < 11; i++) capture.push(quiet, 0);
    const beforeStop = speechFrames / 125 + Number(sealsOnPause);
    expect(updates).toHaveLength(beforeStop);
    expect(capture.finish()).toBeUndefined();
    expect(updates).toHaveLength(speechFrames / 125 + 1);
    expect(updates.at(-1)).toEqual({ id: 0, final: true });
  },
);

it("includes a short voiced tail after a periodic preview when stopping", async () => {
  const updates: SpeechWindowUpdate[] = [];
  const capture = speechChunks(16_000, (update) => updates.push(update));
  const voice = pcm(1500);
  for (let i = 0; i < 125; i++) capture.push(voice, i % 3 ? 0.05 : 0.15);
  expect(updates).toHaveLength(1);
  capture.push(pcm(2600, 240), 0.08);
  expect(capture.finish()).toBeUndefined();
  expect(updates).toHaveLength(2);
  expect(updates[1]).toMatchObject({ id: 0, final: true });
  const samples = await readWav(updates[1].audio!);
  expect(samples.length).toBe(125 * 1024 + 240);
  expect(samples[0]).toBe(1500);
  expect(samples.at(-1)).toBe(2600);
});

it("refreshes on a short follow-up clause but keeps the first short clause one-shot", () => {
  function phrase(capture: ReturnType<typeof speechChunks>, frames: number) {
    const voice = pcm(1500);
    for (let i = 0; i < frames; i++) capture.push(voice, i % 3 ? 0.05 : 0.15);
    const quiet = pcm(0);
    for (let i = 0; i < 11; i++) capture.push(quiet, 0);
  }

  const emit = vi.fn();
  const oneShot = speechChunks(16_000, emit);
  phrase(oneShot, 13); // 0.83 s
  expect(oneShot.finish()).toBeInstanceOf(Blob);
  expect(emit).not.toHaveBeenCalled();

  const capture = speechChunks(16_000, emit);
  phrase(capture, 25);
  expect(emit).toHaveBeenCalledOnce();
  phrase(capture, 13);
  expect(emit).toHaveBeenCalledTimes(2);
  expect(emit).toHaveBeenLastCalledWith({
    id: 0,
    final: false,
    audio: expect.any(Blob),
  });
  phrase(capture, 8); // 0.51 s
  expect(emit).toHaveBeenCalledTimes(2);
});

it("previews a continuous monologue every eight seconds without dropping earlier audio", async () => {
  const updates: SpeechWindowUpdate[] = [];
  const capture = speechChunks(16_000, (update) => updates.push(update));
  for (let i = 0; i < 260; i++)
    capture.push(pcm(1000 + i), i % 3 ? 0.04 : 0.12);
  expect(capture.finish()).toBeUndefined();
  expect(
    updates.map(({ id, final, audio }) => [id, final, audio?.size]),
  ).toEqual([
    [0, false, 44 + 125 * 2048],
    [0, false, 44 + 250 * 2048],
    [0, true, 44 + 260 * 2048],
  ]);
  for (const { audio } of updates) {
    const samples = await readWav(audio!);
    expect(Array.from(samples.filter((_value, i) => i % 1024 === 0))).toEqual(
      Array.from({ length: samples.length / 1024 }, (_, i) => 1000 + i),
    );
  }
});

it("soft-seals at a natural pause after thirty seconds and starts the next window with pre-roll", async () => {
  const updates: SpeechWindowUpdate[] = [];
  const capture = speechChunks(16_000, (update) => updates.push(update));
  const voice = pcm(1500);
  for (let i = 0; i < 470; i++) capture.push(voice, i % 3 ? 0.05 : 0.15);
  expect(updates).toHaveLength(3);
  for (let i = 0; i < 11; i++) capture.push(pcm(i), 0.001);
  expect(updates[3]).toMatchObject({ id: 0, final: true });
  expect(updates[3].audio?.size).toBe(44 + 473 * 2048);
  capture.push(pcm(2600), 0.08);
  expect(capture.finish()).toBeUndefined();
  expect(updates[4]).toMatchObject({ id: 1, final: true });
  const samples = await readWav(updates[4].audio!);
  expect(Array.from(samples.filter((_value, i) => i % 1024 === 0))).toEqual([
    7, 8, 9, 10, 2600,
  ]);
});

it.each([
  [16_000, 704],
  [48_000, 732],
  [96_000, 732],
])("hard-seals at a quiet seam within the API budget at %i Hz", (rate, cap) => {
  const updates: SpeechWindowUpdate[] = [];
  const capture = speechChunks(rate, (update) => updates.push(update));
  const high = pcm(3200),
    low = pcm(1000),
    seam = pcm(350);
  const frames = cap + 80;
  for (let i = 0; i < frames; i++) {
    // Put equal energy minima near the cap; the later one is the seam.
    if (i === cap - 17 || i === cap - 2) capture.push(seam, 0.01);
    else capture.push(i % 5 ? high : low, i % 5 ? 0.098 : 0.031);
  }
  expect(capture.finish()).toBeUndefined();
  const final = updates.filter((update) => update.final);
  expect(final.map(({ id, audio }) => [id, audio?.size])).toEqual([
    [0, 44 + (cap - 1) * 2048],
    [1, 44 + 81 * 2048],
  ]);
  for (const { audio } of updates) {
    expect(audio!.size - 44).toBeLessThanOrEqual(1_500_000);
    expect(4 * Math.ceil(audio!.size / 3)).toBeLessThanOrEqual(2_500_000);
  }
});

it("keeps a non-overlapping pre-roll for the next phrase after compressing a long pause", async () => {
  const clip = vi.fn();
  const capture = speechChunks(16_000, clip);
  for (let i = 0; i < 5; i++) capture.push(pcm(1600), 0.05);
  for (let i = 0; i < 40; i++) capture.push(pcm(i), 0.001);
  for (let i = 0; i < 4; i++) capture.push(pcm(170 + i), 0.005);
  capture.push(pcm(2200), 0.067);
  const samples = await readWav(capture.finish()!);
  const frames = Array.from(
    { length: samples.length / 1024 },
    (_, i) => samples[i * 1024],
  );
  expect(frames).toEqual([
    1600, 1600, 1600, 1600, 1600, 0, 1, 2, 170, 171, 172, 173, 2200,
  ]);
  expect(clip).not.toHaveBeenCalled();
});

it.each([false, true])(
  "rejects steady noise (starts mid-session: %s) without blocking modulated speech",
  async (midSession) => {
    const updates: SpeechWindowUpdate[] = [];
    const capture = speechChunks(16_000, (update) => updates.push(update));
    const hum = pcm(492);
    if (midSession) for (let i = 0; i < 60; i++) capture.push(pcm(0), 0);
    for (let i = 0; i < 375; i++) capture.push(hum, 0.015); // 24 s
    expect(updates).toHaveLength(0);
    const quietVoice = pcm(1500),
      loudVoice = pcm(4300);
    for (let i = 0; i < 60; i++)
      capture.push(i % 3 ? quietVoice : loudVoice, i % 3 ? 0.046 : 0.131);
    for (let i = 0; i < 11; i++) capture.push(hum, 0.015);
    expect(updates).toHaveLength(1);
    const samples = await readWav(updates[0].audio!);
    expect(samples.length).toBe((4 + 60 + 3) * 1024);
    expect(samples[4 * 1024]).toBe(4300);
    expect(capture.finish()).toBeUndefined();
  },
);

it.each([16_000, 48_000, 96_000])(
  "does not preview a 24-second fan hum at %i Hz, with or without quiet pre-roll",
  (rate) => {
    const hum = pcm(492);
    const quiet = pcm(0);
    for (const startsQuiet of [false, true]) {
      const emit = vi.fn();
      const capture = speechChunks(rate, emit);
      if (startsQuiet)
        for (let i = 0; i < Math.ceil((rate * 4) / 1024); i++)
          capture.push(quiet, 0);
      for (let i = 0; i < Math.ceil((rate * 24) / 1024); i++)
        capture.push(hum, 0.015);
      expect(emit).not.toHaveBeenCalled();
      expect(() => capture.finish()).toThrow("No sound recorded");
    }
  },
);

it("protects the previewed prefix when a fan starts during speech", async () => {
  const updates: SpeechWindowUpdate[] = [];
  const capture = speechChunks(16_000, (update) => updates.push(update));
  for (let i = 0; i < 105; i++) capture.push(pcm(1600), i % 3 ? 0.05 : 0.15);
  for (let i = 0; i < 20; i++) capture.push(pcm(450), 0.013);
  expect(updates).toHaveLength(1);
  const prefix = await readWav(updates[0].audio!);
  for (let i = 0; i < 55; i++) capture.push(pcm(425), 0.013);
  expect(updates).toHaveLength(1);
  capture.push(pcm(2800), 0.085);
  expect(capture.finish()).toBeUndefined();
  expect(updates[1]).toMatchObject({ id: 0, final: true });
  const final = await readWav(updates[1].audio!);
  expect(prefix.every((sample, i) => sample === final[i])).toBe(true);
  expect(final.length).toBe(prefix.length + (3 + 4 + 1) * 1024);
  expect(final.at(-1)).toBe(2800);
});
