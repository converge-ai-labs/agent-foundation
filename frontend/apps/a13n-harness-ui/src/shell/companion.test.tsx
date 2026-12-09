// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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
function fixture() {
  const store = new AppearanceStore(window),
    anchor = vi.fn(),
    navigateToThread = vi.fn<HostActions["navigateToThread"]>();
  store.setCompanion("default");
  function tree(mobile = false, activeThreadId?: string) {
    return (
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
  const { store } = fixture();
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
  expect(screen.queryByText("Reset position")).toBeNull();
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
  fireEvent.contextMenu(pet);
  fireEvent.click(screen.getByRole("button", { name: "Reset position" }));
  expect(store.getSnapshot().appearance.companionPosition).toBeNull();
});

it("opens an unambiguous waiting chat by keyboard and keeps other waits explicit", async () => {
  const { update, navigateToThread, anchor } = fixture();
  const user = userEvent.setup();
  const pet = screen.getByRole("button", { name: /Desktop pet/ });
  pet.focus();
  await user.keyboard("{Enter}");
  await user.click(screen.getByRole("button", { name: "Open waiting chat" }));
  expect(navigateToThread).toHaveBeenCalledExactlyOnceWith("only");
  activity.mockReturnValue({
    ...snapshot,
    state: "busy",
    waiting_count: 2,
    waiting_threads: ["a", "b"],
  });
  update();
  fireEvent.contextMenu(pet);
  expect(screen.getByText("Waiting chats: 2")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Open waiting chat" }),
  ).toBeNull();
  update(false, "b");
  fireEvent.click(screen.getByRole("button", { name: "Open waiting chat" }));
  expect(navigateToThread).toHaveBeenLastCalledWith("b");
  activity.mockReturnValue({ ...snapshot, freshness: "stale" });
  update();
  expect(pet.getAttribute("aria-label")).toContain("Activity unavailable");
  pet.focus();
  await user.keyboard(" ");
  expect(
    screen.queryByRole("button", { name: "Open waiting chat" }),
  ).toBeNull();
  expect(
    screen.getByRole("button", { name: "Keep current notifications" }),
  ).toBeTruthy();
  update(true);
  expect(screen.queryByRole("button", { name: /Desktop pet/ })).toBeNull();
  expect(anchor.mock.lastCall?.[0]).toBeNull();
  activity.mockClear();
  update(true);
  expect(activity).not.toHaveBeenCalled();
});
