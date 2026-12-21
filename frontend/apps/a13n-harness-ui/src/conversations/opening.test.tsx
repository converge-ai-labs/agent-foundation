// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
} from "@testing-library/react";
import { useState } from "react";
import {
  ConversationOpening,
  useInitialHistoryFill,
  useInitialReady,
} from "./opening";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function Page({ observed }: { observed: boolean }) {
  const [showAvailable, setShowAvailable] = useState(false);
  const ready = useInitialReady(observed || showAvailable);
  return (
    <ConversationOpening
      ready={ready}
      label="Opening chat…"
      onContinue={() => setShowAvailable(true)}
    >
      <input aria-label="Draft" defaultValue="Retained input" />
    </ConversationOpening>
  );
}

it("offers an explicit way to inspect a stalled initial connection without resubmitting", () => {
  vi.useFakeTimers();
  render(<Page observed={false} />);
  expect(screen.queryByRole("button")).toBeNull();
  act(() => vi.advanceTimersByTime(6000));
  fireEvent.click(screen.getByRole("button", { name: "Open chat" }));
  expect(screen.queryByRole("status")).toBeNull();
  expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe(
    "Retained input",
  );
});

it.each([0, 1, 159, 160])(
  "does not fill a complete viewport at scroll offset %s",
  (scrollTop) => {
    const element = {
      scrollHeight: 762,
      clientHeight: 600,
      scrollTop,
    } as HTMLElement;
    const load = vi.fn();
    const hook = renderHook(() =>
      useInitialHistoryFill({ current: element }, { ...opening, load }),
    );
    expect(hook.result.current).toBe(true);
    expect(load).not.toHaveBeenCalled();
  },
);

const opening = {
  enabled: true,
  canLoad: true,
  skip: false,
  hasEarlier: true,
  source: "source",
  pageCount: 1,
  earlierCursor: "first",
};

it("waits for the selected source and measures each committed page before revealing", async () => {
  vi.useFakeTimers();
  const reader = {
    current: { scrollHeight: 596, clientHeight: 600 } as HTMLElement,
  };
  const completions: ((inserted: boolean) => void)[] = [];
  const load = vi.fn(() => ({
    done: new Promise<boolean>((done) => completions.push(done)),
    cancel: vi.fn(),
  }));
  const hook = renderHook(
    (options) => useInitialHistoryFill(reader, { ...options, load }),
    { initialProps: { ...opening, canLoad: false, hasEarlier: false } },
  );
  expect(hook.result.current).toBe(false);
  act(() => vi.advanceTimersByTime(80));
  expect(load).not.toHaveBeenCalled();
  hook.rerender(opening);
  expect(load).toHaveBeenCalledTimes(1);
  await act(async () => completions[0](true));
  expect(load).toHaveBeenCalledTimes(1); // Promise completion is not a render.
  hook.rerender({ ...opening, pageCount: 2, earlierCursor: "second" });
  expect(load).toHaveBeenCalledTimes(2);
  await act(async () => completions[1](true));
  reader.current = { ...reader.current, scrollHeight: 800 } as HTMLElement;
  hook.rerender({ ...opening, pageCount: 3, earlierCursor: "third" });
  expect(hook.result.current).toBe(true);
  expect(load).toHaveBeenCalledTimes(2);
});

it("spends one 450 ms deadline across offline and in-flight states", async () => {
  vi.useFakeTimers();
  const reader = {
    current: { scrollHeight: 596, clientHeight: 600 } as HTMLElement,
  };
  const cancel = vi.fn();
  let complete!: (inserted: boolean) => void;
  const load = vi.fn(() => ({
    done: new Promise<boolean>((done) => {
      complete = done;
    }),
    cancel,
  }));
  const hook = renderHook(
    (options) => useInitialHistoryFill(reader, { ...options, load }),
    { initialProps: { ...opening, canLoad: false } },
  );
  act(() => vi.advanceTimersByTime(300));
  hook.rerender(opening);
  act(() => vi.advanceTimersByTime(149));
  expect(hook.result.current).toBe(false);
  act(() => vi.advanceTimersByTime(1));
  expect(hook.result.current).toBe(true);
  expect(cancel).toHaveBeenCalledOnce();
  await act(async () => complete(true));
  hook.rerender({ ...opening, pageCount: 2 });
  expect(load).toHaveBeenCalledOnce();
});

it("shares the deadline with zero-height waits and bypasses speculative fetches", () => {
  vi.useFakeTimers();
  const reader = {
    current: { scrollHeight: 0, clientHeight: 0 } as HTMLElement,
  };
  const load = vi.fn();
  const stalled = renderHook(() =>
    useInitialHistoryFill(reader, { ...opening, load }),
  );
  expect(stalled.result.current).toBe(false);
  act(() => vi.advanceTimersByTime(450));
  expect(stalled.result.current).toBe(true);
  expect(load).not.toHaveBeenCalled();
  const bypass = renderHook(() =>
    useInitialHistoryFill(reader, { ...opening, skip: true, load }),
  );
  expect(bypass.result.current).toBe(true);
  expect(load).not.toHaveBeenCalled();
});
