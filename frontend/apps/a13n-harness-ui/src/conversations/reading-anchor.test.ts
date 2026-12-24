// @vitest-environment jsdom
import { beforeEach, afterEach, expect, it, vi } from "vitest";
import {
  captureReadingAnchor,
  prependHeight,
  restoreReadingAnchor,
} from "./reading-anchor";

beforeEach(() => vi.stubGlobal("CSS", { escape: (value: string) => value }));
afterEach(() => vi.unstubAllGlobals());

it("preserves the visible row offset after earlier content changes height", () => {
  const reader = document.createElement("div");
  reader.innerHTML =
    '<section data-turn-id="one"><div data-reading-anchor="hidden"></div><div data-reading-anchor="visible"></div></section>';
  Object.defineProperty(reader, "clientHeight", { value: 600 });
  reader.getBoundingClientRect = () => new DOMRect(0, 100, 500, 600);
  const row = reader.querySelector<HTMLElement>(
    '[data-reading-anchor="visible"]',
  )!;
  let top = 84;
  row.getBoundingClientRect = () => new DOMRect(0, top, 500, 200);
  reader.scrollTop = 300;
  const anchor = captureReadingAnchor(reader);
  expect(anchor).toMatchObject({ id: "visible", turn: "one", contentTop: 284 });
  top += 120;
  restoreReadingAnchor(reader, anchor);
  expect(reader.scrollTop).toBe(420);
});

it("keeps nested execution anchors separate from the chat anchor", () => {
  const reader = document.createElement("div");
  reader.innerHTML =
    '<section data-turn-id="one"><div data-execution-reader><div data-reading-anchor="step"></div></div><div data-reading-anchor="answer"></div></section>';
  Object.defineProperty(reader, "clientHeight", { value: 600 });
  reader.getBoundingClientRect = () => new DOMRect(0, 100, 500, 600);
  const execution = reader.querySelector<HTMLElement>(
    "[data-execution-reader]",
  )!;
  Object.defineProperty(execution, "clientHeight", { value: 200 });
  execution.getBoundingClientRect = () => new DOMRect(0, 100, 500, 200);
  const step = reader.querySelector<HTMLElement>(
    '[data-reading-anchor="step"]',
  )!;
  let stepTop = 100;
  step.getBoundingClientRect = () => new DOMRect(0, stepTop, 500, 100);
  reader.querySelector<HTMLElement>(
    '[data-reading-anchor="answer"]',
  )!.getBoundingClientRect = () => new DOMRect(0, 320, 500, 100);
  reader.scrollTop = 400;
  execution.scrollTop = 100;
  const outer = captureReadingAnchor(reader);
  const inner = captureReadingAnchor(execution);
  expect(outer?.id).toBe("answer");
  expect(inner?.id).toBe("step");
  stepTop += 180;
  restoreReadingAnchor(reader, outer);
  restoreReadingAnchor(execution, inner);
  expect(reader.scrollTop).toBe(400);
  expect(execution.scrollTop).toBe(280);
});

it("uses a surviving visible row and preserves scroll since capture, even with nested duplicate IDs", () => {
  const reader = document.createElement("div");
  reader.innerHTML = `<section data-turn-id="one">
    <div data-execution-reader><div data-reading-anchor="second"></div></div>
    <div data-reading-anchor="first"></div><div data-reading-anchor="second"></div>
  </section>`;
  let scroll = 120;
  const write = vi.fn((value: number) => {
    scroll = value;
  });
  Object.defineProperties(reader, {
    clientHeight: { value: 200 },
    scrollTop: { get: () => scroll, set: write },
  });
  const [nested, first, second] = reader.querySelectorAll<HTMLElement>(
    "[data-reading-anchor]",
  );
  let shift = 0;
  nested.getBoundingClientRect = () => new DOMRect(0, 10, 200, 60);
  first.getBoundingClientRect = () => new DOMRect(0, 100 - scroll, 200, 60);
  second.getBoundingClientRect = () =>
    new DOMRect(0, 160 + shift - scroll, 200, 60);
  const anchor = captureReadingAnchor(reader);
  expect(anchor?.id).toBe("first");
  scroll -= 25;
  restoreReadingAnchor(reader, anchor);
  expect(write).not.toHaveBeenCalled();
  first.remove();
  shift = 70;
  restoreReadingAnchor(reader, anchor, 900);
  expect(write).toHaveBeenCalledExactlyOnceWith(165);
  second.remove();
  write.mockClear();
  restoreReadingAnchor(reader, anchor, 90);
  expect(write).toHaveBeenCalledExactlyOnceWith(255);
});

it("discounts prior tail growth and limits fallback to a committed prepend in the same window", () => {
  const reader = document.createElement("div");
  let height = 500;
  Object.defineProperty(reader, "scrollHeight", { get: () => height });
  const pending = { current: { source: "window", boundary: "2", height } };
  height += 200;
  expect(prependHeight(pending, reader, "window", "2", true)).toBe(0);
  height += 80;
  expect(prependHeight(pending, reader, "window", "1", true)).toBe(80);
  height += 70;
  expect(prependHeight(pending, reader, "other", "0", false)).toBe(0);
  expect(pending.current).toBeNull();
});
