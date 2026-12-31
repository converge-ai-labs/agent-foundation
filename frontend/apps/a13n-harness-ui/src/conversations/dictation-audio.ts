import processor from "./dictation-worklet.js?url&no-inline";

function wav(chunks: ArrayBuffer[], rate: number) {
  const size = chunks.reduce((n, c) => n + c.byteLength, 0);
  const header = new DataView(new ArrayBuffer(44));
  const tag = (at: number, s: string) =>
    [...s].forEach((c, i) => header.setUint8(at + i, c.charCodeAt(0)));
  tag(0, "RIFF");
  header.setUint32(4, size + 36, true);
  tag(8, "WAVE");
  tag(12, "fmt ");
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true);
  header.setUint16(22, 1, true);
  header.setUint32(24, rate, true);
  header.setUint32(28, rate * 2, true);
  header.setUint16(32, 2, true);
  header.setUint16(34, 16, true);
  tag(36, "data");
  header.setUint32(40, size, true);
  return new Blob([header.buffer, ...chunks], { type: "audio/wav" });
}

type CaptureBuffer<T> = {
  push: (pcm: ArrayBuffer, rms: number) => void;
  finish: () => T;
};

export function recordAudio(
  signal: AbortSignal,
  level: (value: number) => void,
  fail: (error: Error) => void,
) {
  return captureAudio(signal, level, fail, (rate) => {
    const chunks: ArrayBuffer[] = [];
    let size = 0;
    let audible = false;
    return {
      push(pcm, rms) {
        size += pcm.byteLength;
        if (size > 10 * 1024 * 1024) {
          fail(new Error("Recording limit reached"));
          return;
        }
        chunks.push(pcm);
        audible ||= rms > 0;
      },
      finish() {
        if (!audible) throw new Error("No sound recorded.");
        return wav(chunks, rate);
      },
    };
  });
}

export function recordChunkedAudio(
  signal: AbortSignal,
  level: (value: number) => void,
  fail: (error: Error) => void,
  onChunk: (wav: Blob) => void,
) {
  return captureAudio(signal, level, fail, (rate) =>
    speechChunks(rate, onChunk),
  );
}

async function captureAudio<T>(
  signal: AbortSignal,
  level: (value: number) => void,
  fail: (error: Error) => void,
  buffer: (rate: number) => CaptureBuffer<T>,
) {
  if (!navigator.mediaDevices?.getUserMedia)
    throw new Error("Microphone unavailable");
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1 },
  });
  const stopTracks = () => stream.getTracks().forEach((track) => track.stop());
  if (signal.aborted) {
    stopTracks();
    signal.throwIfAborted();
  }
  signal.addEventListener("abort", stopTracks, { once: true });
  try {
    const ctx = new AudioContext({ sampleRate: 16000 });
    const close = () => {
      stopTracks();
      if (ctx.state !== "closed") void ctx.close();
    };
    signal.addEventListener("abort", close, { once: true });
    try {
      await Promise.all([ctx.resume(), ctx.audioWorklet.addModule(processor)]);
      signal.throwIfAborted();
      const source = ctx.createMediaStreamSource(stream);
      const node = new AudioWorkletNode(ctx, "dictation-pcm");
      const capture = buffer(ctx.sampleRate);
      let flushed: (() => void) | undefined;
      node.port.onmessage = ({ data }: { data: ArrayBuffer | null }) => {
        if (signal.aborted) return;
        if (data === null) {
          flushed?.();
          return;
        }
        const pcm = new Int16Array(data);
        let sum = 0;
        for (const sample of pcm) sum += (sample / 32768) ** 2;
        const rms = Math.sqrt(sum / pcm.length);
        level(Math.min(1, rms * 6));
        capture.push(data, rms);
      };
      stream.getAudioTracks()[0].onended = () =>
        fail(new Error("Microphone disconnected"));
      source.connect(node);
      node.connect(ctx.destination);
      return async () => {
        let timeout: ReturnType<typeof setTimeout> | undefined;
        let aborted: (() => void) | undefined;
        try {
          signal.throwIfAborted();
          await new Promise<void>((resolve, reject) => {
            flushed = resolve;
            aborted = () => reject(signal.reason);
            signal.addEventListener("abort", aborted, { once: true });
            timeout = setTimeout(
              () => reject(new Error("Recording could not finish.")),
              2000,
            );
            node.port.postMessage("stop");
          });
        } finally {
          clearTimeout(timeout);
          if (aborted) signal.removeEventListener("abort", aborted);
          flushed = undefined;
          node.port.onmessage = null;
          source.disconnect();
          node.disconnect();
          close();
          signal.removeEventListener("abort", close);
        }
        return capture.finish();
      };
    } catch (e) {
      close();
      throw e;
    }
  } catch (e) {
    stopTracks();
    throw e;
  }
}

export function encodeAudio(blob: Blob) {
  return new Promise<string>((resolve, reject) => {
    const file = new FileReader();
    file.onerror = () => reject(file.error);
    file.onload = () => resolve(String(file.result).split(",")[1]);
    file.readAsDataURL(blob);
  });
}

const frameSamples = 1024; // dictation-worklet.js flushes a final partial frame on Stop.

type SpeechFrame = { pcm: ArrayBuffer; rms: number; speech: boolean };

/** A rolling VAD buffer. Only the current utterance and a few quiet frames hold PCM. */
export function speechChunks(
  rate: number,
  emit: (wav: Blob) => void,
): CaptureBuffer<Blob | undefined> {
  const framesFor = (ms: number) =>
    Math.ceil((ms * rate) / 1000 / frameSamples);
  const preRoll = framesFor(250);
  const minSpeech = framesFor(1500);
  const pause = framesFor(700);
  const padding = framesFor(180);
  const maxFrames = framesFor(12_000);
  const splitWindow = framesFor(2000);
  let noise = 0.003;
  let lead: SpeechFrame[] = [];
  let frames: SpeechFrame[] = [];
  let voiced = 0;
  let quiet = 0;
  let streamed = false;

  function flush(count: number) {
    const clip = wav(
      frames.slice(0, count).map(({ pcm }) => pcm),
      rate,
    );
    frames = frames.slice(count);
    voiced = frames.filter(({ speech }) => speech).length;
    quiet = 0;
    for (let i = frames.length - 1; i >= 0 && !frames[i].speech; i--) quiet++;
    if (!voiced) {
      lead = frames.slice(-preRoll);
      frames = [];
      quiet = 0;
    }
    streamed = true;
    emit(clip);
  }

  return {
    push(pcm, rms) {
      const speech =
        rms >= Math.max(0.008, noise * (quiet || !voiced ? 2.5 : 1.7));
      const frame = { pcm, rms, speech };
      if (!speech) noise += (rms - noise) * (rms < noise ? 0.15 : 0.045);
      if (!voiced && !speech) {
        lead.push(frame);
        if (lead.length > preRoll) lead.shift();
        return;
      }
      if (speech) {
        if (!voiced) frames = lead;
        lead = [];
        frames.push(frame);
        voiced++;
        quiet = 0;
      } else {
        quiet++;
        if (quiet <= pause) frames.push(frame);
        if (quiet === pause) {
          if (voiced >= minSpeech) {
            flush(frames.length - quiet + padding);
            return;
          }
          // Keep short phrases together without retaining an arbitrarily long pause.
          frames.length -= quiet - padding;
        }
      }
      if (frames.length >= maxFrames) {
        // Cut at the lowest energy seam in the last ~2s. Prefer a later seam on ties.
        let seam = frames.length - 1;
        for (let i = seam - 1; i >= frames.length - splitWindow; i--) {
          if (frames[i].rms < frames[seam].rms) seam = i;
        }
        flush(seam + 1);
      }
    },
    finish() {
      if (!voiced) {
        if (!streamed) throw new Error("No sound recorded.");
        return;
      }
      const trailing = quiet < pause ? Math.max(0, quiet - padding) : 0;
      const count = frames.length - trailing;
      if (streamed) flush(count);
      else
        return wav(
          frames.slice(0, count).map(({ pcm }) => pcm),
          rate,
        );
    },
  };
}
