type Segment =
  | { state: "queued" | "uploading" | "failed"; audio: Blob }
  | { state: "done"; text: string };

export type ChunkPreview = {
  text: string;
  busy: boolean;
  failed: boolean;
};

const maxPendingAudioBytes = 10 * 1024 * 1024;
// Chinese and Japanese do not add spaces between words at clip boundaries.
const unspaced = String.raw`[\p{Script=Han}\p{Script=Hiragana}\p{Script_Extensions=Katakana}\u3000-\u303F\uFF01-\uFF0F\uFF1A-\uFF20\uFF3B-\uFF40\uFF5B-\uFF65]`;
const unspacedStart = new RegExp(`^${unspaced}`, "u");
const unspacedEnd = new RegExp(`${unspaced}$`, "u");

/** Array indexes are sequence numbers, assigned when the worklet's audio is cut. */
export function dictationChunks(
  signal: AbortSignal,
  upload: (audio: Blob) => Promise<string>,
  change: (preview: ChunkPreview) => void,
) {
  const segments: Segment[] = [];
  const concurrency = 2;
  let active = 0;
  let pendingAudioBytes = 0;

  function pump() {
    if (signal.aborted) return;
    for (let seq = 0; active < concurrency && seq < segments.length; seq++) {
      const segment = segments[seq];
      if (segment.state !== "queued") continue;
      const { audio } = segment;
      segments[seq] = { state: "uploading", audio };
      active++;
      void send(seq, audio);
    }
    change(snapshot());
  }

  async function send(seq: number, audio: Blob) {
    try {
      const text = (await upload(audio)).trim();
      segments[seq] = { state: "done", text };
      pendingAudioBytes -= audio.size;
    } catch {
      segments[seq] = { state: "failed", audio };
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
      busy: active > 0 || segments.some(({ state }) => state === "queued"),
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
      segments.push({ state: "queued", audio });
      pump();
      return true;
    },
    retry() {
      for (const segment of segments) {
        if (segment.state === "failed") segment.state = "queued";
      }
      pump();
    },
    snapshot,
  };
}
