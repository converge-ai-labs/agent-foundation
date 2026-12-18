// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { pageLifecycle } from "../page-lifecycle";
import { ActiveLabel } from "./active-label";
import styles from "./conversation.module.css";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("renders idle labels without running attributes or lifecycle subscriptions", () => {
  const subscribe = vi.spyOn(pageLifecycle, "subscribe");
  render(
    <ActiveLabel className="custom" title="Subagents">
      Subagents - 1 operation
    </ActiveLabel>,
  );

  const label = screen.getByText("Subagents - 1 operation");
  expect(label.className).toBe("custom");
  expect(label.getAttribute("title")).toBe("Subagents");
  expect(label.getAttribute("data-running-label")).toBeNull();
  expect(label.getAttribute("data-running-sweep")).toBeNull();
  expect(label.children).toHaveLength(0);
  expect(subscribe).not.toHaveBeenCalled();
});

it("applies the single-layer sweep only while running and visible", () => {
  let visibility: DocumentVisibilityState = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(
    () => visibility,
  );

  render(
    <ActiveLabel running className="custom">
      Subagents - 1 operation
    </ActiveLabel>,
  );

  const label = screen.getByText("Subagents - 1 operation");
  expect(label.children).toHaveLength(0);
  expect(label.getAttribute("data-running-label")).toBe("true");
  expect(label.getAttribute("data-running-sweep")).toBe("true");
  expect(label.classList.contains("custom")).toBe(true);
  expect(label.classList.contains(styles.runningSweep)).toBe(true);

  act(() => {
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
  });

  expect(label.getAttribute("data-running-label")).toBe("true");
  expect(label.getAttribute("data-running-sweep")).toBeNull();
  expect(label.classList.contains("custom")).toBe(true);
  expect(label.classList.contains(styles.runningSweep)).toBe(false);

  act(() => {
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
  });

  expect(label.getAttribute("data-running-sweep")).toBe("true");
  expect(label.classList.contains(styles.runningSweep)).toBe(true);
});
