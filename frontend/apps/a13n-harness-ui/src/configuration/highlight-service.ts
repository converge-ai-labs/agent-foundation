export type TokenRange = readonly [from: number, to: number, role: number];
export type HighlightMessage = { id: number; code: string; language: string };
export type HighlightReply = {
  id: number;
  tokens: TokenRange[];
  failed?: true;
};

type Job = {
  code: string;
  language: string;
  key?: string;
  priority: number;
  subscribers: Set<(tokens: readonly TokenRange[]) => void>;
};

const CACHE_COST_LIMIT = 500_000;
const JOB_TIMEOUT = 8_000;
const noTokens: readonly TokenRange[] = [];

export function createHighlightService(makeWorker: () => Worker) {
  let worker: Worker | undefined;
  let active:
    | { id: number; job: Job; timeout: ReturnType<typeof setTimeout> }
    | undefined;
  let nextId = 0;
  let scheduled = false;
  let cost = 0;
  const pending: Job[] = [];
  const cache = new Map<string, readonly TokenRange[]>();
  const weight = (tokens: readonly TokenRange[]) => 48 + tokens.length * 32;

  function finish(tokens: readonly TokenRange[], cacheable: boolean) {
    if (!active) return;
    const { timeout, job } = active;
    clearTimeout(timeout);
    active = undefined;
    if (
      cacheable &&
      job.key !== undefined &&
      job.subscribers.size &&
      weight(tokens) <= CACHE_COST_LIMIT
    ) {
      const previous = cache.get(job.key);
      if (previous) {
        cost -= weight(previous);
        cache.delete(job.key);
      }
      cache.set(job.key, tokens);
      cost += weight(tokens);
      for (const [key, value] of cache) {
        if (cost <= CACHE_COST_LIMIT) break;
        cache.delete(key);
        cost -= weight(value);
      }
    }
    for (const receive of job.subscribers) receive(tokens);
    schedule();
  }

  function fail() {
    worker?.terminate();
    worker = undefined;
    finish(noTokens, false);
  }

  function schedule() {
    if (scheduled || active || !pending.length) return;
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      if (active || !pending.length) return;
      let index = 0;
      for (let i = 1; i < pending.length; i++)
        if (pending[i]!.priority > pending[index]!.priority) index = i;
      const [job] = pending.splice(index, 1);
      if (!job?.subscribers.size) {
        schedule();
        return;
      }
      const id = ++nextId;
      active = { id, job, timeout: setTimeout(fail, JOB_TIMEOUT) };
      try {
        if (!worker) {
          const owner = makeWorker();
          worker = owner;
          owner.onmessage = ({ data }: MessageEvent<HighlightReply>) => {
            if (worker === owner && data.id === active?.id)
              finish(data.tokens, !data.failed);
          };
          owner.onerror = owner.onmessageerror = () => {
            if (worker === owner) fail();
          };
        }
        worker.postMessage({
          id,
          code: job.code,
          language: job.language,
        } satisfies HighlightMessage);
      } catch {
        fail();
      }
    });
  }

  return {
    peek(key: string) {
      return cache.get(key);
    },
    request(
      input: Omit<Job, "subscribers">,
      receive: (tokens: readonly TokenRange[]) => void,
    ) {
      if (input.key !== undefined) {
        const cached = cache.get(input.key);
        if (cached) {
          cache.delete(input.key);
          cache.set(input.key, cached);
          let subscribed = true;
          queueMicrotask(() => {
            if (subscribed) receive(cached);
          });
          return () => {
            subscribed = false;
          };
        }
      }
      const existing =
        input.key === undefined
          ? undefined
          : active?.job.key === input.key
            ? active.job
            : pending.find((job) => job.key === input.key);
      const job = existing ?? { ...input, subscribers: new Set() };
      job.priority = Math.max(job.priority, input.priority);
      job.subscribers.add(receive);
      if (!existing) pending.push(job);
      schedule();
      return () => {
        job.subscribers.delete(receive);
        const index = job.subscribers.size ? -1 : pending.indexOf(job);
        if (index >= 0) pending.splice(index, 1);
      };
    },
  };
}

export const highlightService = createHighlightService(
  () =>
    new Worker(new URL("./file-highlight.worker.ts", import.meta.url), {
      type: "module",
    }),
);
