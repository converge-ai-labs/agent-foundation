type Segment =
  | { state: "queued" | "uploading" | "failed"; audio: Blob }
  | { state: "done"; text: string };

export type ChunkPreview = {
  text: string;
  busy: boolean;
  failed: boolean;
};

/** Array indexes are sequence numbers, assigned when the worklet's audio is cut. */
export function dictationChunks(
  signal: AbortSignal,
  upload: (audio: Blob) => Promise<string>,
  change: (preview: ChunkPreview) => void,
) {
  const segments: Segment[] = [];
  const concurrency = 2;
  let active = 0;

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
    } catch {
      segments[seq] = { state: "failed", audio };
    } finally {
      active--;
      pump();
    }
  }

  function snapshot(): ChunkPreview {
    const ordered: string[] = [];
    for (const segment of segments) {
      if (segment.state !== "done") break;
      if (segment.text) ordered.push(segment.text);
    }
    return {
      text: ordered.join(" "),
      busy: active > 0 || segments.some(({ state }) => state === "queued"),
      failed: segments.some(({ state }) => state === "failed"),
    };
  }

  return {
    add(audio: Blob) {
      segments.push({ state: "queued", audio });
      pump();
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
