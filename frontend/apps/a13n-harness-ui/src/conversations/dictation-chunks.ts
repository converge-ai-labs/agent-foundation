type Segment =
  | { state: "queued" | "uploading"; audio: Blob; attempts: number }
  | {
      state: "waiting";
      audio: Blob;
      attempts: number;
      timer: ReturnType<typeof setTimeout>;
    }
  | { state: "failed"; audio: Blob }
  | { state: "done"; text: string };

export type ChunkPreview = {
  text: string;
  busy: boolean;
  failed: boolean;
};

export type ChunkQueueOptions = {
  retryDelay?: (attempt: number, stopped: boolean) => number;
};

const maxPendingAudioBytes = 10 * 1024 * 1024;
const recordingBackoffMs = [800, 1600, 3200, 5000];
const postStopBackoffMs = [600, 1500];
// Chinese and Japanese do not add spaces between words at clip boundaries.
const unspaced = String.raw`[\p{Script=Han}\p{Script=Hiragana}\p{Script_Extensions=Katakana}\u3000-\u303F\uFF01-\uFF0F\uFF1A-\uFF20\uFF3B-\uFF40\uFF5B-\uFF65]`;
const unspacedStart = new RegExp(`^${unspaced}`, "u");
const unspacedEnd = new RegExp(`${unspaced}$`, "u");

function defaultRetryDelay(attempt: number, stopped: boolean) {
  const schedule = stopped ? postStopBackoffMs : recordingBackoffMs;
  return schedule[Math.min(attempt, schedule.length - 1)];
}

/** Array indexes are sequence numbers, assigned when the worklet's audio is cut. */
export function dictationChunks(
  signal: AbortSignal,
  upload: (audio: Blob) => Promise<string>,
  change: (preview: ChunkPreview) => void,
  options?: ChunkQueueOptions,
) {
  const segments: Segment[] = [];
  const concurrency = 2;
  const retryDelay = options?.retryDelay ?? defaultRetryDelay;
  let active = 0;
  let pendingAudioBytes = 0;
  let stopped = false;

  function clearTimers() {
    for (const segment of segments) {
      if (segment.state === "waiting") clearTimeout(segment.timer);
    }
  }
  signal.addEventListener("abort", clearTimers, { once: true });

  function wakeWaiting(resetAttempts: boolean) {
    for (let seq = 0; seq < segments.length; seq++) {
      const segment = segments[seq];
      if (segment.state !== "waiting") continue;
      clearTimeout(segment.timer);
      segments[seq] = {
        state: "queued",
        audio: segment.audio,
        attempts: resetAttempts ? 0 : segment.attempts,
      };
    }
  }

  function scheduleRetry(seq: number, audio: Blob, attempts: number) {
    const delay = retryDelay(attempts, stopped);
    const timer = setTimeout(() => {
      const current = segments[seq];
      if (signal.aborted || !current || current.state !== "waiting") return;
      segments[seq] = { state: "queued", audio, attempts: attempts + 1 };
      pump();
    }, delay);
    segments[seq] = { state: "waiting", audio, attempts, timer };
  }

  function pump() {
    if (signal.aborted) return;
    for (let seq = 0; active < concurrency && seq < segments.length; seq++) {
      const segment = segments[seq];
      if (segment.state !== "queued") continue;
      const { audio, attempts } = segment;
      segments[seq] = { state: "uploading", audio, attempts };
      active++;
      void send(seq, audio, attempts);
    }
    change(snapshot());
  }

  async function send(seq: number, audio: Blob, attempts: number) {
    try {
      const text = (await upload(audio)).trim();
      segments[seq] = { state: "done", text };
      pendingAudioBytes -= audio.size;
      // Connectivity or rate limits just cleared; drain buffered retries immediately.
      wakeWaiting(true);
    } catch {
      if (!signal.aborted) {
        if (!stopped || attempts < postStopBackoffMs.length) {
          scheduleRetry(seq, audio, attempts);
        } else {
          segments[seq] = { state: "failed", audio };
        }
      }
    } finally {
      active--;
      pump();
    }
  }

  function snapshot(): ChunkPreview {
    let text = "";
    for (const segment of segments) {
      if (segment.state !== "done") break;
      if (!segment.text) continue;
      if (text && !unspacedEnd.test(text) && !unspacedStart.test(segment.text))
        text += " ";
      text += segment.text;
    }
    return {
      text,
      busy:
        active > 0 ||
        segments.some(({ state }) => state === "queued" || state === "waiting"),
      failed: segments.some(({ state }) => state === "failed"),
    };
  }

  return {
    add(audio: Blob) {
      if (
        signal.aborted ||
        pendingAudioBytes + audio.size > maxPendingAudioBytes
      )
        return false;
      pendingAudioBytes += audio.size;
      segments.push({ state: "queued", audio, attempts: 0 });
      pump();
      return true;
    },
    drain() {
      if (signal.aborted || stopped) return;
      stopped = true;
      wakeWaiting(true);
      pump();
    },
    retry() {
      if (signal.aborted) return;
      for (let seq = 0; seq < segments.length; seq++) {
        const segment = segments[seq];
        if (segment.state === "failed") {
          segments[seq] = {
            state: "queued",
            audio: segment.audio,
            attempts: 0,
          };
        }
      }
      pump();
    },
    snapshot,
  };
}
