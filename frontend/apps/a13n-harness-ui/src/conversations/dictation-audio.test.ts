import { afterEach, expect, it, vi } from "vitest";
import { recordAudio } from "./dictation-audio";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function audioFixture() {
  const track = { stop: vi.fn() };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  const microphone = vi.fn(async () => stream);
  const close = vi.fn(async () => {});
  const port = { postMessage: vi.fn(), onmessage: null };
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: microphone } });
  vi.stubGlobal(
    "AudioContext",
    class {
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
