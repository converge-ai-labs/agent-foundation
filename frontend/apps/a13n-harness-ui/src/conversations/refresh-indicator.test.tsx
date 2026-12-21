import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { RefreshIndicator } from "./refresh-indicator";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("shows hairline immediately, delays pill 200ms with 400ms min dwell, and upgrades at 4s with retry", () => {
  vi.useFakeTimers();
  const retry = vi.fn();
  const view = render(<RefreshIndicator active retry={retry} />);

  expect(document.querySelector("[data-refresh-indicator]")).not.toBeNull();
  expect(screen.queryByRole("status")).toBeNull();

  act(() => vi.advanceTimersByTime(200));
  expect(screen.getByRole("status").textContent).toBe("Refreshing…");
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();

  act(() => vi.advanceTimersByTime(3800));
  expect(screen.getByRole("status").textContent).toContain("Still refreshing…");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalledTimes(1);

  // Brief deactivation still holds the pill for the 400ms minimum dwell if just shown.
  view.rerender(<RefreshIndicator active={false} retry={retry} />);
  expect(screen.queryByRole("status")).toBeNull();

  // Test minimum dwell right after the pill appears.
  view.rerender(<RefreshIndicator active retry={retry} />);
  act(() => vi.advanceTimersByTime(200));
  expect(screen.getByRole("status")).toBeTruthy();
  act(() => vi.advanceTimersByTime(100));
  view.rerender(<RefreshIndicator active={false} retry={retry} />);
  expect(screen.getByRole("status")).toBeTruthy();
  act(() => vi.advanceTimersByTime(300));
  expect(screen.queryByRole("status")).toBeNull();
});
