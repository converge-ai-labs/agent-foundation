import { afterEach, expect, it, vi } from "vitest";
import { PageLifecycle } from "./page-lifecycle";
import { mockPage } from "../tests/page-events";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("parks a standalone app synchronously and resumes once", () => {
  const page = mockPage(true);
  const lifecycle = new PageLifecycle();
  const changed = vi.fn();
  const stop = lifecycle.subscribe(changed);
  page.hide();
  expect(lifecycle.getSnapshot()).toEqual({
    phase: "quiesced",
    online: true,
    generation: 1,
  });
  page.pagehide();
  page.freeze();
  page.pageshow();
  expect(lifecycle.getSnapshot().phase).toBe("quiesced");
  page.show();
  page.pageshow();
  page.network(true);
  expect(lifecycle.getSnapshot().generation).toBe(2);
  expect(changed).toHaveBeenCalledTimes(2);
  stop();
});

it.each(["pagehide", "freeze"] as const)(
  "bypasses tab grace on %s and fences older deadlines",
  (event) => {
    vi.useFakeTimers();
    const page = mockPage();
    const lifecycle = new PageLifecycle();
    const stop = lifecycle.subscribe(() => {});
    page.hide();
    expect(lifecycle.getSnapshot().phase).toBe("grace");
    vi.advanceTimersByTime(10000);
    page[event]();
    expect(lifecycle.getSnapshot().phase).toBe("quiesced");
    page.show();
    page.hide();
    vi.advanceTimersByTime(14999);
    expect(lifecycle.getSnapshot().phase).toBe("grace");
    vi.advanceTimersByTime(1);
    expect(lifecycle.getSnapshot().phase).toBe("quiesced");
    expect(lifecycle.getSnapshot().generation).toBe(5);
    stop();
  },
);

it("does not resume on online while hidden or pageshow while hidden", () => {
  const page = mockPage(true, false);
  const lifecycle = new PageLifecycle();
  const stop = lifecycle.subscribe(() => {});
  expect(lifecycle.getSnapshot().online).toBe(false);
  page.hide();
  page.network(true);
  page.pageshow();
  expect(lifecycle.getSnapshot().phase).toBe("quiesced");
  page.show();
  expect(lifecycle.getSnapshot()).toMatchObject({
    phase: "visible",
    online: true,
  });
  stop();
});

it("resumes a frozen but still visible document without a visibility transition", () => {
  const page = mockPage();
  const lifecycle = new PageLifecycle();
  const changed = vi.fn();
  const stop = lifecycle.subscribe(changed);
  try {
    page.freeze();
    expect(lifecycle.getSnapshot().phase).toBe("quiesced");
    page.resume();
    page.resume();
    page.pageshow();
    expect(lifecycle.getSnapshot()).toEqual({
      phase: "visible",
      online: true,
      generation: 2,
    });
    expect(changed).toHaveBeenCalledTimes(2);
  } finally {
    stop();
  }
});
