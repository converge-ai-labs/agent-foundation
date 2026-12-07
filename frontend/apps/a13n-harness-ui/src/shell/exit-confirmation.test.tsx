// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { PreferencesPage } from "../configuration/settings";
import { AppearanceProvider } from "../appearance/react";
import { LanguageProvider } from "../i18n/language";
import {
  getConfirmCloseInAppWindow,
  setConfirmCloseInAppWindow,
  subscribeConfirmCloseInAppWindow,
} from "./exit-confirmation";

vi.mock("./notifications", () => ({ NotificationSettings: () => null }));

const key = "a13n-harness-ui.confirm-close-app-window";
const label = "Confirm before closing or reloading";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  setConfirmCloseInAppWindow(true);
  localStorage.clear();
});

it("persists local changes and follows local storage changes from another window", () => {
  const listener = vi.fn();
  const unsubscribe = subscribeConfirmCloseInAppWindow(listener);
  try {
    expect(getConfirmCloseInAppWindow()).toBe(true);
    setConfirmCloseInAppWindow(false);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(key)).toBe("off");
    expect(getConfirmCloseInAppWindow()).toBe(false);
    localStorage.setItem(key, "on");
    window.dispatchEvent(
      new StorageEvent("storage", { key, storageArea: sessionStorage }),
    );
    expect(listener).toHaveBeenCalledTimes(1);
    window.dispatchEvent(
      new StorageEvent("storage", { key, storageArea: localStorage }),
    );
    expect(listener).toHaveBeenCalledTimes(2);
    expect(getConfirmCloseInAppWindow()).toBe(true);
  } finally {
    unsubscribe();
  }
});

it("keeps the current setting when a browser denies writes", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("Storage blocked", "SecurityError");
  });
  setConfirmCloseInAppWindow(false);
  expect(getConfirmCloseInAppWindow()).toBe(false);
});

it("only shows the setting in a standalone window and updates the switch live", () => {
  const display = Object.assign(new EventTarget(), { matches: false });
  vi.stubGlobal("matchMedia", (query: string) =>
    query === "(display-mode: standalone)"
      ? display
      : Object.assign(new EventTarget(), { matches: false }),
  );
  render(
    <MemoryRouter initialEntries={["/settings"]}>
      <AppearanceProvider>
        <LanguageProvider>
          <PreferencesPage />
        </LanguageProvider>
      </AppearanceProvider>
    </MemoryRouter>,
  );
  expect(screen.queryByRole("switch", { name: label })).toBeNull();
  act(() => {
    display.matches = true;
    display.dispatchEvent(new Event("change"));
  });
  const setting = screen.getByRole("switch", { name: label });
  expect(setting.getAttribute("aria-checked")).toBe("true");
  act(() => setConfirmCloseInAppWindow(false));
  expect(setting.getAttribute("aria-checked")).toBe("false");
});
