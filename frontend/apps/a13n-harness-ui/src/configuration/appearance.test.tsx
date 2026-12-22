// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AppearanceProvider } from "../appearance/react";
import { AppearanceStore } from "../appearance/store";
import { AppearanceSettings } from "./appearance";
import { LanguageProvider } from "../i18n/language";
import { i18n } from "../i18n";
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});
it("edits independent sizes, resets them, and reports persistence failure", async () => {
  await i18n.changeLanguage("en");
  const store = new AppearanceStore(window);
  render(
    <AppearanceProvider store={store}>
      <LanguageProvider>
        <AppearanceSettings />
      </LanguageProvider>
    </AppearanceProvider>,
  );
  const disclosure = screen.getByText("Typography & terminal");
  expect(disclosure.closest("details")?.open).toBe(false);
  await userEvent.click(disclosure);
  const code = () =>
    screen.getByRole<HTMLInputElement>("spinbutton", { name: "Code" });
  expect(code().closest('[data-slot="quantity-control"]')?.textContent).toBe(
    "px",
  );
  fireEvent.input(code(), { target: { value: "18" } });
  expect(store.getSnapshot().appearance.sizes.code).toBe(18);
  await userEvent.click(disclosure);
  expect(screen.getByText("Customized")).toBeTruthy();
  await userEvent.click(disclosure);
  expect(
    (
      screen.getByRole("spinbutton", {
        name: "Conversation",
      }) as HTMLInputElement
    ).value,
  ).toBe("15");
  code().focus();
  fireEvent.input(code(), { target: { value: "99" } });
  expect(code().checkValidity()).toBe(false);
  expect(store.getSnapshot().appearance.sizes.code).toBe(18);
  await userEvent.keyboard("{Enter}");
  expect(code().value).toBe("18");
  expect(document.activeElement).toBe(code());
  fireEvent.input(code(), { target: { value: "99" } });
  fireEvent.blur(code());
  expect(code().value).toBe("18");
  await userEvent.click(
    screen.getByRole("button", { name: "Reset Code font size" }),
  );
  expect(code().value).toBe("12");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("quota");
  });
  await userEvent.click(screen.getByRole("combobox", { name: "Theme" }));
  await userEvent.click(
    await screen.findByRole("option", { name: "Default Dark" }),
  );
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(screen.getByRole("status").textContent).toContain("this page only");
  await userEvent.click(
    screen.getByRole("combobox", { name: "Terminal theme" }),
  );
  await userEvent.click(
    await screen.findByRole("option", { name: "Default Light" }),
  );
  expect(store.getSnapshot()).toMatchObject({
    terminalDark: false,
    terminalSkin: "core:light",
    appearance: { terminalTheme: "core:light" },
  });
  await userEvent.click(
    screen.getByRole("combobox", { name: "Terminal theme" }),
  );
  await userEvent.click(await screen.findByRole("option", { name: "Dracula" }));
  expect(store.getSnapshot()).toMatchObject({
    terminalDark: true,
    terminalSkin: "core:dracula",
    appearance: { terminalTheme: "core:dracula" },
  });
  const previewTerminal = screen.getByText(/echo "Hello, 世界"/);
  expect(previewTerminal.getAttribute("data-terminal-theme")).toBe("dark");
  expect(previewTerminal.getAttribute("data-terminal-skin")).toBe(
    "core:dracula",
  );
  act(() => store.setSize("navigation", 16));
  await userEvent.click(
    screen.getByRole("button", { name: "Reset appearance" }),
  );
  expect(store.getSnapshot().appearance.sizes.navigation).toBe(13);
  expect(store.getSnapshot().appearance.terminalTheme).toBe("system");
  expect(store.getSnapshot().terminalSkin).toBe("core:light");
  expect(document.documentElement.classList.contains("dark")).toBe(false);
});
