import type { SpeechWindowUpdate } from "./dictation-audio";

type PendingAudio = {
  audio: Blob;
  state: "queued" | "waiting" | "failed";
  recordingAttempts: number;
  postStopAttempts: number;
  timer?: ReturnType<typeof setTimeout>;
};

type UploadAttempt = {
  audio: Blob;
  abort: AbortController;
  final: boolean;
};

type WindowSlot = {
  text: string;
  sealed: boolean;
  inFlight?: UploadAttempt;
  pending?: PendingAudio;
};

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
// Chinese and Japanese do not add spaces between words at window boundaries.
const unspaced = String.raw`[\p{Script=Han}\p{Script=Hiragana}\p{Script_Extensions=Katakana}\u3000-\u303F\uFF01-\uFF0F\uFF1A-\uFF20\uFF3B-\uFF40\uFF5B-\uFF65]`;
const unspacedStart = new RegExp(`^${unspaced}`, "u");
const unspacedEnd = new RegExp(`${unspaced}$`, "u");

function defaultRetryDelay(attempt: number, stopped: boolean) {
  const schedule = stopped ? postStopBackoffMs : recordingBackoffMs;
  return schedule[Math.min(attempt, schedule.length - 1)];
}

/** Each window retains its confirmed text and at most one newer buffered WAV. */
export function dictationChunks(
  signal: AbortSignal,
  upload: (audio: Blob, attemptSignal: AbortSignal) => Promise<string>,
  change: (preview: ChunkPreview) => void,
  options?: ChunkQueueOptions,
) {
  const windows: WindowSlot[] = [];
  const retryDelay = options?.retryDelay ?? defaultRetryDelay;
  let active = false;
  let stopped = false;

  signal.addEventListener(
    "abort",
    () => {
      for (const slot of windows) clearTimeout(slot.pending?.timer);
    },
    { once: true },
  );

  function totalPendingBytes() {
    return windows.reduce(
      (total, { inFlight, pending }) =>
        total + (inFlight?.audio.size ?? 0) + (pending?.audio.size ?? 0),
      0,
    );
  }

  function wakeWaiting(resetRecordingBackoff: boolean) {
    for (const { pending } of windows) {
      if (pending?.state !== "waiting") continue;
      clearTimeout(pending.timer);
      pending.timer = undefined;
      pending.state = "queued";
      if (resetRecordingBackoff) pending.recordingAttempts = 0;
    }
  }

  function preemptPreview(slot: WindowSlot) {
    if (slot.pending && slot.inFlight && !slot.inFlight.final)
      slot.inFlight.abort.abort();
  }

  function pump() {
    if (signal.aborted) return;
    if (!active) {
      const slot = windows.find(({ pending }) => pending?.state === "queued");
      if (slot?.pending) {
        const pending = slot.pending;
        const attempt = {
          audio: pending.audio,
          abort: new AbortController(),
          final: slot.sealed,
        };
        slot.pending = undefined;
        slot.inFlight = attempt;
        active = true;
        void send(slot, attempt, pending);
      }
    }
    change(snapshot());
  }

  async function send(
    slot: WindowSlot,
    { audio, abort }: UploadAttempt,
    { recordingAttempts, postStopAttempts }: PendingAudio,
  ) {
    const onAbort = () => abort.abort(signal.reason);
    signal.addEventListener("abort", onAbort, { once: true });
    try {
      const text = (await upload(audio, abort.signal)).trim();
      if (signal.aborted || abort.signal.aborted) return;
      slot.text = text;
      // A successful upload can wake waiting windows, but cannot give them
      // additional post-Stop retries.
      wakeWaiting(!stopped);
    } catch {
      if (signal.aborted || abort.signal.aborted) return;
      const pending: PendingAudio = {
        audio: slot.pending?.audio ?? audio,
        state: "failed",
        recordingAttempts,
        postStopAttempts,
      };
      clearTimeout(slot.pending?.timer);
      slot.pending = pending;
      if (!stopped || postStopAttempts < postStopBackoffMs.length) {
        const delay = retryDelay(
          stopped ? postStopAttempts : recordingAttempts,
          stopped,
        );
        if (stopped) pending.postStopAttempts++;
        else pending.recordingAttempts++;
        pending.state = "waiting";
        pending.timer = setTimeout(() => {
          pending.timer = undefined;
          pending.state = "queued";
          pump();
        }, delay);
      }
    } finally {
      signal.removeEventListener("abort", onAbort);
      slot.inFlight = undefined;
      active = false;
      pump();
    }
  }

  function snapshot(): ChunkPreview {
    let text = "";
    for (const slot of windows) {
      if (slot.text) {
        if (text && !unspacedEnd.test(text) && !unspacedStart.test(slot.text))
          text += " ";
        text += slot.text;
      }
      if (!slot.sealed || slot.inFlight || slot.pending) break;
    }
    return {
      text,
      busy:
        active ||
        windows.some(({ pending }) => pending && pending.state !== "failed"),
      failed: windows.some(({ pending }) => pending?.state === "failed"),
    };
  }

  return {
    update({ id, audio, final }: SpeechWindowUpdate) {
      if (signal.aborted) return false;
      const slot = windows[id] ?? { text: "", sealed: false };
      if (audio) {
        const nextTotal =
          totalPendingBytes() - (slot.pending?.audio.size ?? 0) + audio.size;
        if (nextTotal > maxPendingAudioBytes) return false;
        if (slot.pending && slot.pending.state !== "failed") {
          // Keep any live timer and attempt counts on the upgraded snapshot.
          slot.pending.audio = audio;
        } else {
          slot.pending = {
            audio,
            state: "queued",
            recordingAttempts: 0,
            postStopAttempts: 0,
          };
        }
      }
      windows[id] = slot;
      if (final) {
        slot.sealed = true;
        preemptPreview(slot);
      }
      pump();
      return true;
    },
    drain() {
      if (signal.aborted || stopped) return;
      stopped = true;
      wakeWaiting(false);
      for (const slot of windows) {
        slot.sealed = true;
        preemptPreview(slot);
      }
      pump();
    },
    retry() {
      if (signal.aborted) return;
      for (const { pending } of windows) {
        if (pending?.state !== "failed") continue;
        pending.state = "queued";
        pending.recordingAttempts = 0;
        pending.postStopAttempts = 0;
      }
      pump();
    },
    snapshot,
  };
}
