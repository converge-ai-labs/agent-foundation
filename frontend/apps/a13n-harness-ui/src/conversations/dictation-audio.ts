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

type SpeechFrame = {
  pcm: ArrayBuffer;
  rms: number;
  index: number;
  speech: boolean;
};

/** A rolling VAD buffer. Only the current utterance and a few quiet frames hold PCM. */
export function speechChunks(
  rate: number,
  emit: (wav: Blob) => void,
): CaptureBuffer<Blob | undefined> {
  const framesFor = (ms: number) =>
    Math.ceil((ms * rate) / 1000 / frameSamples);
  // The capture device may use a different sample rate than requested.
  const maxFrames = Math.min(
    framesFor(12_000),
    Math.floor(1_500_000 / (frameSamples * 2)),
  );
  const preRoll = Math.min(framesFor(250), Math.floor(maxFrames / 4));
  const splitWindow = Math.min(framesFor(2000), Math.floor(maxFrames / 3));
  const stabilityWindow = Math.min(
    framesFor(3200),
    Math.floor(maxFrames * 0.75),
  );
  const minSpeech = framesFor(1500);
  const pause = framesFor(700);
  const padding = framesFor(180);
  const recentRms: number[] = [];
  let index = 0;
  let noise = 0.003;
  let lead: SpeechFrame[] = [];
  let frames: SpeechFrame[] = [];
  let voiced = 0;
  let quiet = 0;
  let streamed = false;

  function rememberLead(frame: SpeechFrame) {
    lead.push(frame);
    if (lead.length > preRoll) lead.shift();
  }

  function keepSilenceAsLead(silence: SpeechFrame[]) {
    lead = [...silence, ...lead].slice(-preRoll);
  }

  function recount(through = index - 1) {
    voiced = frames.filter(({ speech }) => speech).length;
    const lastVoice = frames.findLast(({ speech }) => speech);
    if (lastVoice) {
      quiet = through - lastVoice.index;
    } else {
      keepSilenceAsLead(frames);
      frames = [];
      quiet = 0;
    }
  }

  function flush(count: number) {
    const clip = wav(
      frames.slice(0, count).map(({ pcm }) => pcm),
      rate,
    );
    frames = frames.slice(count);
    recount();
    streamed = true;
    emit(clip);
  }

  function paddedEnd() {
    return Math.min(
      frames.length,
      frames.findLastIndex(({ speech }) => speech) + 1 + padding,
    );
  }

  function settlePause() {
    const end = paddedEnd();
    if (voiced >= minSpeech) {
      flush(end);
    } else {
      // Keep short phrases together with just padding and the next onset's pre-roll.
      keepSilenceAsLead(frames.splice(end));
    }
  }

  function adaptSteadyNoise(rms: number, current: number) {
    recentRms.push(rms);
    if (recentRms.length > stabilityWindow) recentRms.shift();
    if (recentRms.length < stabilityWindow) return 0;
    const minimum = Math.min(...recentRms);
    if (minimum <= noise || Math.max(...recentRms) >= minimum * 2.2) return 0;
    noise += (minimum - noise) * 0.25;
    // Reclassify buffered frames from this window after a steady noise floor
    // rises. A fan starting up must not become a voiced phrase of its own.
    let revised = false;
    const floor = minimum * 1.7;
    const first = current - stabilityWindow + 1;
    for (let i = frames.length - 1; i >= 0 && frames[i].index >= first; i--) {
      const frame = frames[i];
      if (frame.speech && frame.rms < floor) {
        frame.speech = false;
        revised = true;
      }
    }
    if (revised) {
      recount(current - 1);
      if (quiet >= pause) settlePause();
    }
    return floor;
  }

  return {
    push(pcm, rms) {
      const current = index++;
      const steadyFloor = adaptSteadyNoise(rms, current);
      const speech =
        rms >=
        Math.max(0.008, steadyFloor, noise * (quiet || !voiced ? 2.5 : 1.7));
      const frame = { pcm, rms, index: current, speech };
      if (!speech) noise += (rms - noise) * (rms < noise ? 0.15 : 0.045);
      if (speech) {
        frames.push(...lead, frame);
        lead = [];
        voiced++;
        quiet = 0;
      } else if (!voiced) {
        rememberLead(frame);
        return;
      } else {
        quiet++;
        if (quiet <= pause) frames.push(frame);
        else rememberLead(frame);
        if (quiet === pause) settlePause();
      }
      if (frames.length >= maxFrames) {
        // Cut at a quiet seam without exceeding the byte cap, even if pre-roll
        // pushed us past the limit. Prefer a later seam on ties.
        let seam = maxFrames - 1;
        for (let i = seam - 1; i >= maxFrames - splitWindow; i--) {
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
      const count = paddedEnd();
      if (streamed) flush(count);
      else
        return wav(
          frames.slice(0, count).map(({ pcm }) => pcm),
          rate,
        );
    },
  };
}
