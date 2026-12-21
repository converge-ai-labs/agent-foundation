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
      useInitialHistoryFill(
        { current: element },
        { enabled: true, skip: false, hasEarlier: true, load },
      ),
    );
    expect(hook.result.current).toBe(true);
    expect(load).not.toHaveBeenCalled();
  },
);

it.each([true, false])(
  "reveals a genuinely short window after one bounded fetch (early response: %s)",
  async (early) => {
    vi.useFakeTimers();
    let complete!: () => void;
    const element = { scrollHeight: 596, clientHeight: 600 } as HTMLElement;
    const reader = { current: element };
    const cancel = vi.fn();
    const load = vi.fn(() => ({
      done: new Promise<void>((done) => {
        complete = done;
      }),
      cancel,
    }));
    const hook = renderHook(() =>
      useInitialHistoryFill(reader, {
        enabled: true,
        skip: false,
        hasEarlier: true,
        load,
      }),
    );
    expect(hook.result.current).toBe(false);
    if (early) await act(async () => complete());
    else act(() => vi.advanceTimersByTime(250));
    expect(hook.result.current).toBe(true);
    expect(cancel).toHaveBeenCalledTimes(early ? 0 : 1);
    await act(async () => complete());
    hook.rerender();
    expect(load).toHaveBeenCalledOnce();
  },
);
