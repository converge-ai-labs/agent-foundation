import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { a13nLogoUrl } from "a13n-ui";
import { I18nextProvider } from "react-i18next";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { i18n } from "../i18n";
import { Preferences } from "../features/settings/preferences";
import {
  APPEARANCE_KEY,
  AppearanceProvider,
  parseConsolePreference,
  useAppearance,
  useRegisterPluginThemes,
} from "./appearance";

let favicon: HTMLLinkElement;

beforeEach(async () => {
  await i18n.changeLanguage("en");
  localStorage.clear();
  document.documentElement.classList.remove("dark");
  delete document.documentElement.dataset.skin;
  document.head
    .querySelectorAll("link[data-a13n-skin]")
    .forEach((el) => el.remove());
  favicon = document.createElement("link");
  favicon.id = "a13n-favicon";
  favicon.rel = "icon";
  favicon.type = "image/svg+xml";
  favicon.href = a13nLogoUrl;
  document.head.append(favicon);
});

afterEach(() => {
  cleanup();
  favicon.remove();
  document.head
    .querySelectorAll("link[data-a13n-skin]")
    .forEach((el) => el.remove());
  document.documentElement.classList.remove("dark");
  delete document.documentElement.dataset.skin;
  localStorage.clear();
  vi.restoreAllMocks();
});

it("parses legacy light/dark/system strings and paired JSON preferences", () => {
  expect(parseConsolePreference(null)).toEqual({
    theme: "default",
    light: "core:light",
    dark: "core:dark",
  });
  expect(parseConsolePreference("dark")).toEqual({
    theme: "core:dark",
    light: "core:light",
    dark: "core:dark",
  });
  expect(parseConsolePreference("light")).toEqual({
    theme: "core:light",
    light: "core:light",
    dark: "core:dark",
  });
  expect(parseConsolePreference("system")).toEqual({
    theme: "system",
    light: "core:light",
    dark: "core:dark",
  });
  expect(
    parseConsolePreference(
      JSON.stringify({
        version: 1,
        theme: "system",
        light: "core:paper",
        dark: "core:dracula",
      }),
    ),
  ).toEqual({
    theme: "system",
    light: "core:paper",
    dark: "core:dracula",
  });
});

it("applies built-in themes synchronously, supports Follow system pairing, and swaps plugin themes atomically", async () => {
  let systemDark = false;
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", () => ({
    get matches() {
      return systemDark;
    },
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  }));

  function Harness() {
    const appearance = useAppearance();
    const setPluginThemes = useRegisterPluginThemes()!;
    return (
      <>
        <div data-testid="resolved">{appearance.resolved.entry.ref}</div>
        <div data-testid="dark">{String(appearance.dark)}</div>
        <button
          type="button"
          onClick={() => appearance.setTheme("core:dracula")}
        >
          Pick Dracula
        </button>
        <button
          type="button"
          onClick={() => {
            appearance.setTheme("system");
            appearance.setSystemLight("core:paper");
            appearance.setSystemDark("core:dracula");
          }}
        >
          Pair System
        </button>
        <button
          type="button"
          onClick={() =>
            setPluginThemes(
              [
                {
                  ref: "acme.skin:mocha",
                  appId: "acme.skin",
                  appName: "Acme",
                  id: "mocha",
                  label: "Acme Mocha",
                  appearance: "dark",
                  preview: ["#1e1e2e", "#cba6f7"],
                  stylesheetUrl:
                    "/api/v1/app-plugins/acme.skin/assets/1.0/mocha.css",
                  title: "Acme Console",
                  faviconUrl:
                    "/api/v1/app-plugins/acme.skin/assets/1.0/favicon.png",
                },
              ],
              "acme.skin:mocha",
            )
          }
        >
          Load Org Plugin
        </button>
        <button type="button" onClick={() => appearance.setTheme("default")}>
          Use Org Default
        </button>
        <Preferences />
      </>
    );
  }

  const { unmount } = render(
    <I18nextProvider i18n={i18n}>
      <AppearanceProvider>
        <Harness />
      </AppearanceProvider>
    </I18nextProvider>,
  );

  expect(screen.getByTestId("resolved").textContent).toBe("core:light");
  expect(document.documentElement.dataset.skin).toBeUndefined();
  // Follow system shows Light theme and Dark theme selectors by default.
  expect(screen.getByRole("combobox", { name: "Light theme" })).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Dark theme" })).toBeTruthy();

  // Built-in Dracula activates synchronously without injecting a plugin <link>.
  act(() => {
    screen.getByRole("button", { name: "Pick Dracula" }).click();
  });
  expect(document.documentElement.dataset.skin).toBe("core:dracula");
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(document.head.querySelector("link[data-a13n-skin]")).toBeNull();
  expect(localStorage.getItem(APPEARANCE_KEY)).toBe("core:dracula");
  expect(screen.queryByRole("combobox", { name: "Light theme" })).toBeNull();

  // System pairing switches between Warm Paper (light) and Dracula (dark).
  act(() => {
    screen.getByRole("button", { name: "Pair System" }).click();
  });
  expect(document.documentElement.dataset.skin).toBe("core:paper");
  expect(document.documentElement.classList.contains("dark")).toBe(false);
  act(() => {
    systemDark = true;
    listeners.forEach((fn) => fn());
  });
  expect(document.documentElement.dataset.skin).toBe("core:dracula");
  expect(document.documentElement.classList.contains("dark")).toBe(true);

  // Organization default plugin theme loads stylesheet atomically before flipping data-skin.
  act(() => {
    screen.getByRole("button", { name: "Load Org Plugin" }).click();
    screen.getByRole("button", { name: "Use Org Default" }).click();
  });
  const link = await waitFor(() => {
    const el = document.head.querySelector<HTMLLinkElement>(
      'link[data-a13n-skin="acme.skin:mocha"]',
    );
    expect(el).not.toBeNull();
    return el!;
  });
  // Before onload, previous skin stays mounted (no flash).
  expect(document.documentElement.dataset.skin).toBe("core:dracula");
  act(() => {
    link.dispatchEvent(new Event("load"));
  });
  await waitFor(() => {
    expect(document.documentElement.dataset.skin).toBe("acme.skin:mocha");
  });
  expect(favicon.getAttribute("href")).toBe(
    "/api/v1/app-plugins/acme.skin/assets/1.0/favicon.png",
  );
  expect(favicon.getAttribute("type")).toBeNull();

  unmount();
  expect(document.head.querySelector("link[data-a13n-skin]")).toBeNull();
  expect(document.documentElement.dataset.skin).toBeUndefined();
  expect(favicon.getAttribute("type")).toBe("image/svg+xml");
  vi.unstubAllGlobals();
});
