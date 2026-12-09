// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AppearanceProvider } from "../appearance/react";
import { AppearanceStore } from "../appearance/store";
import { HostViewContext, HostActionsContext } from "../app-plugins/context";
import type { HostContext, HostActions } from "../app-plugins/contract";
import { DefaultCompanion } from "./companion";

const activity = vi.hoisted(() => vi.fn());
vi.mock("../app-plugins/host-activity", () => ({ useHostActivity: activity }));
const snapshot = {
  freshness: "fresh",
  state: "waiting",
  waiting_count: 1,
  waiting_threads: ["only"],
};
beforeEach(() => {
  activity.mockReturnValue(snapshot);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("innerWidth", 1100);
  vi.stubGlobal("innerHeight", 800);
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function Path() {
  return <output>{useLocation().pathname}</output>;
}
function fixture() {
  const store = new AppearanceStore(window),
    anchor = vi.fn(),
    navigateToThread = vi.fn<HostActions["navigateToThread"]>();
  store.setCompanion("default");
  function tree(mobile = false, activeThreadId?: string) {
    return (
      <MemoryRouter>
        <Path />
        <AppearanceProvider store={store}>
          <HostViewContext
            value={{ isMobile: mobile, activeThreadId } as HostContext}
          >
            <HostActionsContext
              value={{
                navigateToThread,
                navigateToProject: vi.fn(),
                navigateToAppPage: vi.fn(),
                openWorkbenchTab: vi.fn(),
                openHostFile: vi.fn(),
                openNewThread: vi.fn(),
                openNativeTab: vi.fn(),
                toast: vi.fn(),
              }}
            >
              <DefaultCompanion anchor={anchor} />
            </HostActionsContext>
          </HostViewContext>
        </AppearanceProvider>
      </MemoryRouter>
    );
  }
  const view = render(tree());
  return {
    store,
    anchor,
    navigateToThread,
    update: (mobile = false, current?: string) =>
      view.rerender(tree(mobile, current)),
  };
}
function pointer(el: HTMLElement, type: string, x: number, y: number) {
  const event = new MouseEvent(type, {
    bubbles: true,
    cancelable: true,
    clientX: x,
    clientY: y,
    button: 0,
  });
  Object.defineProperties(event, {
    pointerId: { value: 1 },
    isPrimary: { value: true },
  });
  fireEvent(el, event);
}

it("captures drags past a threshold, cancels without saving, and clamps the released position on resize", () => {
  const { store, navigateToThread } = fixture();
  const pet = screen.getByRole("button", { name: /Desktop pet/ });
  pet.setPointerCapture = vi.fn();
  pet.releasePointerCapture = vi.fn();
  vi.spyOn(pet, "getBoundingClientRect").mockReturnValue(
    new DOMRect(1020, 730, 52, 52),
  );
  pointer(pet, "pointerdown", 1030, 740);
  pointer(pet, "pointerup", 1032, 740);
  expect(store.getSnapshot().appearance.companionPosition).toBeNull();
  pointer(pet, "pointerdown", 1030, 740);
  pointer(pet, "pointermove", 900, 600);
  pointer(pet, "pointercancel", 900, 600);
  expect(store.getSnapshot().appearance.companionPosition).toBeNull();
  pointer(pet, "pointerdown", 1030, 740);
  pointer(pet, "pointermove", 910, 660);
  pointer(pet, "pointerup", 910, 660);
  expect(pet.setPointerCapture).toHaveBeenCalledWith(1);
  expect(pet.releasePointerCapture).toHaveBeenCalledWith(1);
  expect(store.getSnapshot().appearance.companionPosition).toEqual({
    x: 900,
    y: 650,
  });
  fireEvent.click(pet, { detail: 1 });
  expect(navigateToThread).not.toHaveBeenCalled();
  expect(screen.queryByRole("menu")).toBeNull();
  vi.stubGlobal("innerWidth", 810);
  vi.stubGlobal("innerHeight", 580);
  fireEvent(window, new Event("resize"));
  expect(pet.parentElement!.style.getPropertyValue("--companion-x")).toBe(
    "742px",
  );
  expect(pet.parentElement!.style.getPropertyValue("--companion-y")).toBe(
    "512px",
  );
  expect(store.getSnapshot().appearance.companionPosition).toEqual({
    x: 900,
    y: 650,
  });
});

it("jumps directly on pointer or keyboard activation only when the destination differs", async () => {
  const { navigateToThread, update } = fixture();
  const pet = screen.getByRole("button", { name: /Desktop pet/ });
  const user = userEvent.setup();
  fireEvent.click(pet, { detail: 1 });
  expect(navigateToThread).toHaveBeenCalledExactlyOnceWith("only");
  pet.focus();
  await user.keyboard("{Enter}");
  expect(navigateToThread).toHaveBeenCalledTimes(2);
  for (const [phase, waiting, current] of [
    ["idle", [], undefined],
    ["busy", [], undefined],
    ["waiting", ["only"], "only"],
    ["waiting", ["a", "b"], undefined],
  ] as const) {
    activity.mockReturnValue({
      ...snapshot,
      state: phase,
      waiting_threads: waiting,
    });
    update(false, current);
    fireEvent.click(pet, { detail: 1 });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(pet.parentElement!.hasAttribute("data-reacting")).toBe(true);
  }
  expect(navigateToThread).toHaveBeenCalledTimes(2);
});

it("clears the click reaction before the longer status hint", () => {
  activity.mockReturnValue({ ...snapshot, state: "idle", waiting_threads: [] });
  fixture();
  const pet = screen.getByRole("button", { name: /Desktop pet/ });
  vi.useFakeTimers();
  try {
    fireEvent.click(pet, { detail: 1 });
    const first = pet.parentElement!.getAttribute("data-reacting");
    expect(first).toBeTruthy();
    fireEvent.click(pet, { detail: 1 });
    const second = pet.parentElement!.getAttribute("data-reacting");
    expect(second).toBeTruthy();
    expect(second).not.toBe(first);
    act(() => vi.advanceTimersByTime(420));
    expect(pet.parentElement!.hasAttribute("data-reacting")).toBe(false);
    expect(pet.parentElement!.querySelector("[data-clicked]")).not.toBeNull();
    act(() => vi.advanceTimersByTime(1780));
    expect(pet.parentElement!.querySelector("[data-clicked]")).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("opens native context actions even when the primary action would jump", async () => {
  const { navigateToThread, update, store, anchor } = fixture();
  const user = userEvent.setup();
  const pet = screen.getByRole("button", { name: /Desktop pet/ });
  fireEvent.contextMenu(pet);
  expect(screen.getByRole("menu", { name: "Desktop pet" })).toBeTruthy();
  fireEvent.click(screen.getByRole("menuitem", { name: "Open waiting chat" }));
  expect(navigateToThread).toHaveBeenCalledExactlyOnceWith("only");
  activity.mockReturnValue({
    ...snapshot,
    state: "busy",
    waiting_threads: ["a", "b"],
    unreadInboxCount: 4,
  });
  update();
  pet.focus();
  await user.keyboard("{Shift>}{F10}{/Shift}");
  expect(
    screen.queryByRole("menuitem", { name: "Open waiting chat" }),
  ).toBeNull();
  expect(screen.getByText("Waiting chats: 2")).toBeTruthy();
  fireEvent.click(screen.getByRole("menuitem", { name: "Open Inbox (4)" }));
  expect(screen.getByText("/inbox")).toBeTruthy();
  activity.mockReturnValue({ ...snapshot, freshness: "stale" });
  update();
  expect(pet.getAttribute("aria-label")).toContain("Activity unavailable");
  pet.focus();
  await user.keyboard(" ");
  expect(
    screen.queryByRole("menuitem", { name: "Open waiting chat" }),
  ).toBeNull();
  fireEvent.click(
    screen.getByRole("menuitem", { name: "Notification settings" }),
  );
  expect(screen.getByText("/settings/notifications")).toBeTruthy();
  activity.mockReturnValue(snapshot);
  update();
  fireEvent.keyDown(pet, { key: "ContextMenu" });
  fireEvent.click(
    screen.getByRole("menuitem", { name: "Keep current notifications" }),
  );
  expect(store.getSnapshot().appearance.companion).toBe("current");
  update(true);
  expect(screen.queryByRole("button", { name: /Desktop pet/ })).toBeNull();
  expect(anchor.mock.lastCall?.[0]).toBeNull();
  activity.mockClear();
  update(true);
  expect(activity).not.toHaveBeenCalled();
});
