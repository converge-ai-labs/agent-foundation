// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BackgroundList } from "./background-card";
import type { BackgroundItem } from "./background-work";

const state = vi.hoisted(() => ({ items: [] as BackgroundItem[] }));
vi.mock("./background-context", () => ({ useBackground: () => state }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it("ticks only while displayed work is running in a visible page", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
  let visibility: DocumentVisibilityState = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(
    () => visibility,
  );
  const intervals = vi.spyOn(globalThis, "setInterval");
  const item: BackgroundItem = {
    target: {
      kind: "tool",
      id: "one",
      threadId: "chat",
      title: "Check results",
    },
    state: "running",
    running: true,
    started: new Date().toISOString(),
    preview: "",
  };
  const view = render(<BackgroundList />);
  expect(intervals).not.toHaveBeenCalled();
  state.items = [item];
  view.rerender(<BackgroundList />);
  expect(intervals).toHaveBeenCalledTimes(1);
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.getByText("2s")).toBeTruthy();
  act(() => {
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
  });
  act(() => vi.advanceTimersByTime(3000));
  expect(screen.getByText("2s")).toBeTruthy();
  act(() => {
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(screen.getByText("5s")).toBeTruthy();
  expect(intervals).toHaveBeenCalledTimes(2);
  state.items = [
    {
      ...item,
      state: "completed",
      running: false,
      ended: new Date().toISOString(),
    },
  ];
  view.rerender(<BackgroundList />);
  act(() => vi.advanceTimersByTime(5000));
  expect(intervals).toHaveBeenCalledTimes(2);
  expect(screen.getByText("5s")).toBeTruthy();
});
