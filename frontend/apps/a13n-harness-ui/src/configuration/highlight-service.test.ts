import { expect, it, vi } from "vitest";
import {
  createHighlightService,
  type HighlightMessage,
  type HighlightReply,
  type TokenRange,
} from "./highlight-service";

const nextJob = () => new Promise<void>((resolve) => queueMicrotask(resolve));

it("shares one worker, prioritizes visible work and cancels stale subscribers", async () => {
  const worker = {
    postMessage: vi.fn<(input: HighlightMessage) => void>(),
    terminate: vi.fn(),
    onmessage: undefined as ((e: { data: HighlightReply }) => void) | undefined,
  };
  const makeWorker = vi.fn(() => worker as unknown as Worker);
  const highlight = createHighlightService(makeWorker);
  const job = { language: "bash", code: "echo 1" };
  const canceled = vi.fn();
  const text = vi.fn();
  const diff = vi.fn();
  const equivalent = vi.fn();
  highlight.request({ ...job, priority: 1, key: "patch" }, diff);
  highlight.request({ ...job, priority: 2, key: "patch" }, equivalent);
  highlight.request({ ...job, priority: 2, key: "skipped" }, canceled)();
  const cancel = highlight.request({ ...job, priority: 3 }, text);
  await nextJob();
  expect(worker.postMessage).toHaveBeenCalledExactlyOnceWith({ ...job, id: 1 });
  cancel();
  worker.onmessage?.({ data: { id: 1, tokens: [] } });
  await nextJob();
  expect(worker.postMessage).toHaveBeenCalledTimes(2);
  const tokens: TokenRange[] = [[0, 4, 3]];
  worker.onmessage?.({ data: { id: 1, tokens: [] } });
  expect(diff).not.toHaveBeenCalled();
  worker.onmessage?.({ data: { id: 2, tokens } });
  expect(highlight.peek("patch")).toBe(tokens);
  expect(diff).toHaveBeenCalledExactlyOnceWith(tokens);
  expect(equivalent).toHaveBeenCalledExactlyOnceWith(tokens);
  expect(text).not.toHaveBeenCalled();
  expect(canceled).not.toHaveBeenCalled();
  const cached = vi.fn();
  highlight.request({ ...job, priority: 1, key: "patch" }, cached);
  await nextJob();
  expect(cached).toHaveBeenCalledExactlyOnceWith(tokens);
  expect(makeWorker).toHaveBeenCalledOnce();
});

it("leaves failed jobs plain and starts a fresh worker for subsequent work", async () => {
  const worker = {
    postMessage: vi.fn(),
    onmessageerror: undefined as (() => void) | undefined,
    terminate: vi.fn(),
  };
  const makeWorker = vi.fn(() => worker as unknown as Worker);
  const highlight = createHighlightService(makeWorker);
  const receive = vi.fn();
  const job = { code: "const n = 1", language: "javascript", priority: 1 };
  highlight.request(job, receive);
  await nextJob();
  worker.onmessageerror?.();
  expect(receive).toHaveBeenCalledExactlyOnceWith([]);
  expect(worker.terminate).toHaveBeenCalledOnce();
  const cancel = highlight.request(job, vi.fn());
  await nextJob();
  expect(makeWorker).toHaveBeenCalledTimes(2);
  cancel();
  worker.onmessageerror?.();
});

it("does not cache a recoverable worker reply for the same key", async () => {
  const worker = {
    postMessage: vi.fn<(input: HighlightMessage) => void>(),
    onmessage: undefined as ((e: { data: HighlightReply }) => void) | undefined,
  };
  const makeWorker = vi.fn(() => worker as unknown as Worker);
  const highlight = createHighlightService(makeWorker);
  const job = { code: "echo 1", language: "bash", priority: 2, key: "visible" };
  const receive = vi.fn();
  highlight.request(job, receive);
  await nextJob();
  worker.onmessage?.({ data: { id: 1, tokens: [], failed: true } });
  expect(receive).toHaveBeenCalledExactlyOnceWith([]);
  expect(highlight.peek(job.key)).toBeUndefined();
  highlight.request(job, receive);
  await nextJob();
  const tokens: TokenRange[] = [[0, 4, 3]];
  worker.onmessage?.({ data: { id: 2, tokens } });
  expect(receive).toHaveBeenLastCalledWith(tokens);
  expect(highlight.peek(job.key)).toBe(tokens);
  expect(makeWorker).toHaveBeenCalledOnce();
});
