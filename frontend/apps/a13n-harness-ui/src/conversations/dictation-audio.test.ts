import { afterEach, expect, it, vi } from "vitest";
import { recordAudio, speechChunks } from "./dictation-audio";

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

it("cuts at a pause with pre-roll and trailing padding and flushes a short audible tail", async () => {
  const pieces: Blob[] = [];
  const capture = speechChunks(16_000, (piece) => pieces.push(piece));
  for (let i = 0; i < 8; i++) capture.push(pcm(80 + i), 0.003);
  for (let i = 0; i < 25; i++) capture.push(pcm(1200), 0.04);
  for (let i = 0; i < 10; i++) capture.push(pcm(40), 0.001);
  expect(pieces).toHaveLength(0);
  capture.push(pcm(40), 0.001);
  expect(pieces).toHaveLength(1);
  const first = await readWav(pieces[0]);
  expect(first.length).toBe(1024 * (4 + 25 + 3));
  expect(first[0]).toBe(84);
  expect(first[1024 * 4]).toBe(1200);
  expect(first.at(-1)).toBe(40);
  capture.push(pcm(-1500, 240), 0.05);
  expect(capture.finish()).toBeUndefined();
  expect(pieces).toHaveLength(2);
  const last = await readWav(pieces[1]);
  expect(last.length).toBe(4 * 1024 + 240);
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

it("splits a monologue at the recent energy minimum and keeps recording beyond 10 MiB", async () => {
  const sizes: number[] = [];
  const capture = speechChunks(16_000, (piece) => sizes.push(piece.size));
  const voice = pcm(1800);
  for (let i = 0; i < 188; i++)
    capture.push(i === 169 ? pcm(300) : voice, i === 169 ? 0.01 : 0.055);
  expect(sizes).toEqual([44 + 170 * 2048]);
  for (let i = 0; i < 5200; i++) capture.push(voice, 0.055);
  expect(capture.finish()).toBeUndefined();
  expect(Math.max(...sizes)).toBeLessThan(44 + 235 * 2048); // 15 s upper bound
  expect(sizes.reduce((a, b) => a + b - 44, 0)).toBe(5388 * 2048);
});
