import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { useRef } from "react";
import { useTranscriptScroll } from "./use-transcript-scroll";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function setup(initialLevel?: string) {
  let level = initialLevel;
  let identity = "first";
  let resize!: () => void;
  let scroll!: ReturnType<typeof useTranscriptScroll>;
  let height = 2000;
  let inserted = 0;
  const writes = vi.fn();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resize = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  function Transcript({
    level,
    identity,
  }: {
    level?: string;
    identity: string;
  }) {
    const ref = useRef<HTMLDivElement>(null);
    scroll = useTranscriptScroll(ref, level, identity);
    return (
      <div
        data-session-stage
        ref={(node) => {
          if (!node) return;
          Object.defineProperties(node, {
            scrollHeight: { configurable: true, get: () => height },
            clientHeight: { configurable: true, value: 500 },
          });
          node.scrollTo = (options) => {
            if (typeof options !== "object") return;
            writes(options);
            if (options.behavior !== "smooth")
              node.scrollTop = Math.min(options.top ?? 0, height - 500);
          };
        }}
      >
        <div ref={ref}>
          <div
            key={level}
            data-run="current"
            ref={(node) => {
              if (node)
                node.getBoundingClientRect = () =>
                  new DOMRect(
                    0,
                    inserted -
                      node.closest<HTMLElement>("[data-session-stage]")!
                        .scrollTop,
                    700,
                    2000,
                  );
            }}
          >
            Messages
          </div>
        </div>
        <output>{scroll.showJump ? "Jump to latest" : "At latest"}</output>
      </div>
    );
  }
  const view = render(<Transcript level={level} identity={identity} />);
  const stage = view.container.querySelector<HTMLElement>(
    "[data-session-stage]",
  )!;
  return {
    stage,
    writes,
    switchLevel(next: string) {
      level = next;
      view.rerender(<Transcript level={level} identity={identity} />);
    },
    switchRun(next: string) {
      identity = next;
      view.rerender(<Transcript level={level} identity={identity} />);
    },
    scroll: () => scroll,
    resize: () => act(resize),
    grow(amount: number) {
      height += amount;
    },
    prepend(amount: number) {
      height += amount;
      inserted += amount;
    },
    readAt(top: number) {
      fireEvent.wheel(stage, { deltaY: -200 });
      stage.scrollTop = top;
      fireEvent.scroll(stage);
    },
  };
}

it("stops following on the reader's gesture before a resize can steal the viewport", () => {
  const view = setup();
  expect(view.stage.scrollTop).toBe(1500);
  fireEvent.wheel(view.stage, { deltaY: -200 });
  view.grow(300);
  view.resize();
  expect(view.stage.scrollTop).toBe(1500);
  expect(screen.getByText("Jump to latest")).toBeTruthy();
});

it("restores a prepended run instantly without re-enabling live following", () => {
  const view = setup();
  view.readAt(100);
  const before = view.stage
    .querySelector("[data-run]")!
    .getBoundingClientRect().top;
  const restore = view.scroll().preservePosition();
  view.prepend(800);
  act(restore);
  fireEvent.scroll(view.stage);
  view.resize();
  expect(
    view.stage.querySelector("[data-run]")!.getBoundingClientRect().top,
  ).toBe(before);
  expect(view.stage.scrollTop).toBe(900);
  expect(screen.getByText("Jump to latest")).toBeTruthy();
  expect(view.writes.mock.calls.at(-1)?.[0].behavior).toBe("instant");
});

it("keeps layout updates from restarting an explicit smooth jump", () => {
  const view = setup();
  view.readAt(100);
  act(() => view.scroll().jumpToLatest());
  view.writes.mockClear();
  view.grow(300);
  view.resize();
  view.stage.scrollTop = 700;
  fireEvent.scroll(view.stage);
  expect(view.writes).not.toHaveBeenCalled();
  expect(screen.getByText("At latest")).toBeTruthy();
  fireEvent(view.stage, new Event("scrollend"));
  expect(view.stage.scrollTop).toBe(1800);
  view.grow(200);
  view.resize();
  expect(view.stage.scrollTop).toBe(2000);
});

it("lets a reader interrupt a jump and follows again when they reach the end", () => {
  const view = setup();
  view.readAt(100);
  act(() => view.scroll().jumpToLatest());
  view.readAt(300);
  view.resize();
  expect(view.stage.scrollTop).toBe(300);
  view.stage.scrollTop = 1500;
  fireEvent.scroll(view.stage);
  expect(screen.getByText("At latest")).toBeTruthy();
  view.grow(200);
  view.resize();
  expect(view.stage.scrollTop).toBe(1700);
});

it("returns to the latest output once at submission, then respects further reader scrolling", () => {
  const view = setup();
  view.readAt(100);
  act(() => view.scroll().followLatest());
  view.grow(100);
  view.resize();
  expect(view.stage.scrollTop).toBe(1600);
  view.readAt(900);
  view.grow(400);
  view.resize();
  expect(view.stage.scrollTop).toBe(900);
});

it.each(["wheel", "ArrowDown", "PageDown", "End", " "])(
  "keeps the jump hidden and follows new output after %s at the bottom without a scroll event",
  (input) => {
    const view = setup();
    // Browser scroll heights are rounded, while scrollTop can be fractional.
    view.stage.scrollTop = 1499.5;
    if (input === "wheel") fireEvent.wheel(view.stage, { deltaY: 200 });
    else fireEvent.keyDown(view.stage, { key: input });
    expect(screen.getByText("At latest")).toBeTruthy();
    view.grow(300);
    view.resize();
    expect(view.stage.scrollTop).toBe(1800);
    expect(screen.getByText("At latest")).toBeTruthy();
  },
);

it("shows the jump only once an upward gesture actually leaves the latest output", () => {
  const view = setup();
  fireEvent.wheel(view.stage, { deltaY: -200 });
  expect(screen.getByText("At latest")).toBeTruthy();
  view.stage.scrollTop = 1000;
  fireEvent.scroll(view.stage);
  expect(screen.getByText("Jump to latest")).toBeTruthy();
});

it("resumes following when a scrollbar gesture ends at the bottom without a scroll event", () => {
  const view = setup();
  fireEvent.pointerDown(view.stage);
  fireEvent.pointerUp(view.stage);
  view.grow(300);
  view.resize();
  expect(view.stage.scrollTop).toBe(1800);
  expect(screen.getByText("At latest")).toBeTruthy();
});

it("updates the jump from the actual distance when layout changes without a reader scroll", () => {
  const view = setup();
  view.readAt(1200);
  expect(screen.getByText("Jump to latest")).toBeTruthy();
  view.grow(-250);
  view.resize();
  expect(screen.getByText("At latest")).toBeTruthy();
});

it("restores the same Run before paint when a level switch replaces its DOM", () => {
  const view = setup();
  view.readAt(100);
  const oldRun = view.stage.querySelector("[data-run]");
  view.prepend(400);
  view.switchLevel("debug");
  expect(view.stage.querySelector("[data-run]")).not.toBe(oldRun);
  expect(
    view.stage.querySelector("[data-run]")!.getBoundingClientRect().top,
  ).toBe(-100);
  expect(view.stage.scrollTop).toBe(500);
  view.grow(200);
  view.resize();
  expect(view.stage.scrollTop).toBe(500);
});

it("keeps following the latest output across a level switch", () => {
  const view = setup();
  view.grow(400);
  view.switchLevel("chat");
  expect(view.stage.scrollTop).toBe(1900);
  expect(view.writes.mock.calls.at(-1)?.[0].behavior).toBe("instant");
});

it("keeps a visible message in place when earlier content is inserted inside the same Run", () => {
  const view = setup();
  const run = view.stage.querySelector<HTMLElement>("[data-run]")!;
  const message = document.createElement("p");
  message.dataset.messageId = "item_300";
  run.append(message);
  let offset = 300;
  message.getBoundingClientRect = () =>
    new DOMRect(0, offset - view.stage.scrollTop, 700, 100);
  view.readAt(300.5);
  const top = message.getBoundingClientRect().top;
  const restore = view.scroll().preservePosition();
  offset += 700.25;
  view.grow(700.25);
  view.writes.mockClear();
  act(restore);
  expect(message.getBoundingClientRect().top).toBe(top);
  expect(view.stage.scrollTop).toBe(1000.75);
  expect(view.writes.mock.calls).toEqual([
    [{ top: 1000.75, behavior: "instant" }],
  ]);
  expect(screen.getByText("Jump to latest")).toBeTruthy();
});

it("anchors the visible request when history grows before an offscreen reply", () => {
  const view = setup();
  const run = view.stage.querySelector<HTMLElement>("[data-run]")!;
  const request = document.createElement("p");
  const reply = document.createElement("p");
  request.dataset.messageId = "request";
  reply.dataset.messageId = "reply";
  run.append(request, reply);
  let replyTop = 800;
  request.getBoundingClientRect = () =>
    new DOMRect(0, -view.stage.scrollTop, 700, 700);
  reply.getBoundingClientRect = () =>
    new DOMRect(0, replyTop - view.stage.scrollTop, 700, 100);
  view.readAt(100);
  const before = request.getBoundingClientRect().top;
  const restore = view.scroll().preservePosition();
  replyTop += 200;
  view.grow(200);
  act(restore);
  expect(request.getBoundingClientRect().top).toBe(before);
  expect(view.stage.scrollTop).toBe(100);
});

it.each(["wheel", "ArrowUp"])(
  "keeps a small upward %s movement near the bottom instead of snapping back",
  (input) => {
    const view = setup();
    if (input === "wheel") fireEvent.wheel(view.stage, { deltaY: -40 });
    else fireEvent.keyDown(view.stage, { key: input });
    view.stage.scrollTop = 1460;
    fireEvent.scroll(view.stage);
    if (input !== "wheel") fireEvent.keyUp(view.stage, { key: input });
    fireEvent(view.stage, new Event("scrollend"));
    expect(view.stage.scrollTop).toBe(1460);
    // The jump button can remain hidden nearby without resuming following.
    expect(screen.getByText("At latest")).toBeTruthy();
    view.grow(300);
    view.resize();
    expect(view.stage.scrollTop).toBe(1460);
    expect(screen.getByText("Jump to latest")).toBeTruthy();
  },
);

it("keeps upward intent when keyup precedes the first animated scroll frame", () => {
  const view = setup();
  fireEvent.keyDown(view.stage, { key: "ArrowUp" });
  fireEvent.keyUp(view.stage, { key: "ArrowUp" });
  // A queued scroll event can still describe the old bottom position.
  fireEvent.scroll(view.stage);
  view.stage.scrollTop = 1460;
  fireEvent.scroll(view.stage);
  fireEvent(view.stage, new Event("scrollend"));
  view.resize();
  expect(view.stage.scrollTop).toBe(1460);
});

it("opens Debug at the beginning and does not follow content that finishes loading", () => {
  const view = setup("debug");
  expect(view.stage.scrollTop).toBe(0);
  view.grow(-1600);
  view.resize();
  fireEvent(view.stage, new Event("scrollend"));
  view.grow(2000);
  view.resize();
  expect(view.stage.scrollTop).toBe(0);
  expect(screen.getByText("Jump to latest")).toBeTruthy();
});

it("resets another Run and cached back navigation to the top without stealing the sidebar scroll", () => {
  const view = setup();
  expect(view.stage.scrollTop).toBe(1500);
  view.switchRun("second");
  expect(view.stage.scrollTop).toBe(0);
  view.grow(400);
  view.resize();
  expect(view.stage.scrollTop).toBe(0);
  view.readAt(600);
  view.switchRun("first");
  expect(view.stage.scrollTop).toBe(0);
});
