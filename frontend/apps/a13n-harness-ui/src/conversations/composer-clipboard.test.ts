import { afterEach, expect, it, vi } from "vitest";
import type { Transport } from "../transport/client";
import {
  getClipboardFile,
  readComposerClipboard,
  retainClipboardFiles,
} from "./composer-clipboard";

afterEach(() => vi.useRealTimers());

it("bounds local clipboard bytes to the current Transport, ticket and lifetime", () => {
  vi.useFakeTimers();
  const controller = new AbortController();
  const transport = { signal: controller.signal } as Transport;
  const other = {} as Transport;
  const file = new File(["bytes"], "source.txt");
  const files = new Map([["key", file]]);
  const first = retainClipboardFiles(transport, files);
  expect(getClipboardFile(transport, first, "key")).toBe(file);
  expect(getClipboardFile(other, first, "key")).toBeUndefined();
  const second = retainClipboardFiles(transport, files);
  expect(getClipboardFile(transport, first, "key")).toBeUndefined();
  vi.advanceTimersByTime(5 * 60 * 1000);
  expect(getClipboardFile(transport, second, "key")).toBeUndefined();
  const third = retainClipboardFiles(transport, files);
  controller.abort();
  expect(getClipboardFile(transport, third, "key")).toBeUndefined();
  expect(vi.getTimerCount()).toBe(0);
});

it("rejects malformed versions, path-like IDs, and excessive attachment counts", () => {
  const key = `inline-${crypto.randomUUID()}`;
  const part = {
    kind: "attachment",
    key,
    source: { kind: "ready", id: "attachment-one" },
  };
  const payload = {
    version: 2,
    thread: "thread-one",
    draft: "draft-one",
    parts: [part],
  };
  expect(readComposerClipboard(JSON.stringify(payload))).toEqual(payload);
  expect(
    readComposerClipboard(JSON.stringify({ ...payload, thread: "../other" })),
  ).toBeUndefined();
  expect(
    readComposerClipboard(JSON.stringify({ ...payload, version: 1 })),
  ).toBeUndefined();
  expect(
    readComposerClipboard(
      JSON.stringify({
        ...payload,
        parts: Array.from({ length: 9 }, () => part),
      }),
    ),
  ).toBeUndefined();
});
