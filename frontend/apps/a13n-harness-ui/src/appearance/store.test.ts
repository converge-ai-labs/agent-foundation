// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { AppearanceStore, APPEARANCE_KEY, LEGACY_THEME_KEY } from "./store";
import { defaultAppearance } from "./model";

let stop: (() => void) | undefined;
afterEach(() => {
  stop?.();
  stop = undefined;
  localStorage.clear();
  vi.restoreAllMocks();
  document.documentElement.removeAttribute("style");
  document.documentElement.classList.remove("dark");
  delete document.documentElement.dataset.skin;
});

it("migrates the legacy theme once and resets only appearance", () => {
  const themeColor = document.createElement("meta");
  themeColor.name = "theme-color";
  themeColor.content = "#fbfbfd";
  document.head.append(themeColor);
  localStorage.setItem(LEGACY_THEME_KEY, "dark");
  localStorage.setItem("a13n-harness-ui.language", "zh-CN");
  const store = new AppearanceStore(window);
  stop = store.start();
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(document.documentElement.dataset.skin).toBeUndefined();
  expect(themeColor.content).toBe("#1c1c1c");
  expect(localStorage.getItem(LEGACY_THEME_KEY)).toBeNull();
  expect(JSON.parse(localStorage.getItem(APPEARANCE_KEY)!)).toMatchObject({
    version: 1,
    theme: "core:dark",
  });
  store.setSize("code", 18);
  expect(store.getSnapshot().appearance.sizes.composer).toBe(16);
  expect(
    document.documentElement.style.getPropertyValue("--harness-code-size"),
  ).toBe("18px");
  store.reset();
  expect(themeColor.content).toBe("#fbfbfd");
  themeColor.remove();
  expect(new AppearanceStore(window).getSnapshot().appearance).toEqual(
    defaultAppearance(),
  );
  expect(localStorage.getItem("a13n-harness-ui.language")).toBe("zh-CN");
});

it("does not overwrite unknown versions or resurrect a legacy theme", () => {
  const raw = '{"version":2,"theme":"dark"}';
  localStorage.setItem(APPEARANCE_KEY, raw);
  localStorage.setItem(LEGACY_THEME_KEY, "dark");
  const store = new AppearanceStore(window);
  stop = store.start();
  expect(store.getSnapshot().appearance).toEqual(defaultAppearance());
  expect(localStorage.getItem(APPEARANCE_KEY)).toBe(raw);
});

it("keeps memory changes and legacy data after failed writes, then recovers", () => {
  localStorage.setItem(LEGACY_THEME_KEY, "dark");
  const write = vi
    .spyOn(Storage.prototype, "setItem")
    .mockImplementation(() => {
      throw new Error("quota");
    });
  const store = new AppearanceStore(window);
  stop = store.start();
  store.setSize("conversation", 20);
  expect(store.getSnapshot()).toMatchObject({
    saveFailed: true,
    appearance: { theme: "core:dark", sizes: { conversation: 20 } },
  });
  expect(
    document.documentElement.style.getPropertyValue("--harness-prose-size"),
  ).toBe("20px");
  expect(localStorage.getItem(LEGACY_THEME_KEY)).toBe("dark");
  write.mockRestore();
  store.setSize("navigation", 16);
  expect(store.getSnapshot().saveFailed).toBe(false);
  expect(localStorage.getItem(LEGACY_THEME_KEY)).toBeNull();
});

it("works when reading storage is unavailable", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("denied");
  });
  const store = new AppearanceStore(window);
  expect(store.getSnapshot().appearance).toEqual(defaultAppearance());
});

it("applies remote snapshots and deletion without write-back", () => {
  const store = new AppearanceStore(window);
  stop = store.start();
  const write = vi.spyOn(Storage.prototype, "setItem");
  const remote = {
    ...defaultAppearance(),
    theme: "core:dark" as const,
    companion: "fixture:cat" as const,
    companionPosition: { x: 40, y: 33 },
    sizes: { ...defaultAppearance().sizes, terminal: 20 },
  };
  window.dispatchEvent(
    new StorageEvent("storage", {
      key: APPEARANCE_KEY,
      newValue: JSON.stringify(remote),
      storageArea: localStorage,
    }),
  );
  expect(store.getSnapshot()).toMatchObject({ dark: true, appearance: remote });
  window.dispatchEvent(
    new StorageEvent("storage", { key: APPEARANCE_KEY, newValue: null }),
  );
  expect(store.getSnapshot().appearance).toEqual(defaultAppearance());
  expect(write).not.toHaveBeenCalled();
});

it("listens to system theme only while selected and pairs custom light/dark themes", () => {
  let dark = true;
  const callbacks = new Set<() => void>();
  vi.stubGlobal("matchMedia", () => ({
    matches: dark,
    addEventListener: (_: string, fn: () => void) => callbacks.add(fn),
    removeEventListener: (_: string, fn: () => void) => callbacks.delete(fn),
  }));
  const store = new AppearanceStore(window);
  stop = store.start();
  expect(callbacks.size).toBe(0);
  store.setTheme("system");
  store.setSystemLightTheme("core:paper");
  store.setSystemDarkTheme("core:dracula");
  expect(callbacks.size).toBe(1);
  expect(store.getSnapshot().dark).toBe(true);
  expect(document.documentElement.dataset.skin).toBe("core:dracula");
  dark = false;
  callbacks.forEach((fn) => fn());
  expect(store.getSnapshot().dark).toBe(false);
  expect(document.documentElement.dataset.skin).toBe("core:paper");
  store.setTheme("core:dark");
  expect(callbacks.size).toBe(0);
  expect(store.getSnapshot().dark).toBe(true);
  expect(document.documentElement.dataset.skin).toBeUndefined();
  store.setTheme("system");
  stop();
  expect(callbacks.size).toBe(0);
  vi.unstubAllGlobals();
});

it("paints built-in Dracula synchronously and updates meta[theme-color]", () => {
  const themeColor = document.createElement("meta");
  themeColor.name = "theme-color";
  themeColor.content = "#fbfbfd";
  document.head.append(themeColor);
  const store = new AppearanceStore(window);
  stop = store.start();
  store.setTheme("core:dracula");
  expect(store.getSnapshot()).toMatchObject({
    dark: true,
    terminalDark: true,
    terminalSkin: "core:dracula",
    appearance: { theme: "core:dracula" },
  });
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(document.documentElement.dataset.skin).toBe("core:dracula");
  document.documentElement.style.setProperty(
    "--harness-theme-color",
    "#21222c",
  );
  store.syncThemeColor();
  expect(themeColor.content).toBe("#21222c");
  themeColor.remove();
});

it("resolves independent built-in terminal presets without changing page theme", () => {
  const store = new AppearanceStore(window);
  stop = store.start();
  store.setTheme("core:dracula");
  expect(store.getSnapshot()).toMatchObject({
    dark: true,
    terminalDark: true,
    terminalSkin: "core:dracula",
  });

  // Override terminal with a light built-in preset while page stays Dracula.
  store.setTerminalTheme("core:paper");
  expect(store.getSnapshot()).toMatchObject({
    dark: true,
    terminalDark: false,
    terminalSkin: "core:paper",
    appearance: { theme: "core:dracula", terminalTheme: "core:paper" },
  });
  expect(document.documentElement.dataset.skin).toBe("core:dracula");

  // Legacy light/dark setters normalize to base core refs.
  store.setTerminalTheme("light");
  expect(store.getSnapshot()).toMatchObject({
    terminalDark: false,
    terminalSkin: "core:light",
    appearance: { terminalTheme: "core:light" },
  });
  store.setTerminalTheme("dark");
  expect(store.getSnapshot()).toMatchObject({
    terminalDark: true,
    terminalSkin: "core:dark",
    appearance: { terminalTheme: "core:dark" },
  });

  // Switch page to light and pair an independent dark terminal preset.
  store.setTheme("core:light");
  store.setTerminalTheme("core:tokyo-night");
  expect(store.getSnapshot()).toMatchObject({
    dark: false,
    terminalDark: true,
    terminalSkin: "core:tokyo-night",
  });
  expect(document.documentElement.dataset.skin).toBeUndefined();

  // Following theme tracks the active page preset again.
  store.setTerminalTheme("system");
  expect(store.getSnapshot()).toMatchObject({
    dark: false,
    terminalDark: false,
    terminalSkin: "core:light",
  });
});

it("persists companion choice and position and resets both", () => {
  const store = new AppearanceStore(window);
  store.setCompanion("default");
  store.setCompanionPosition({ x: 124, y: 62 });
  expect(new AppearanceStore(window).getSnapshot().appearance).toMatchObject({
    companion: "default",
    companionPosition: { x: 124, y: 62 },
  });
  store.reset();
  expect(new AppearanceStore(window).getSnapshot().appearance).toMatchObject({
    companion: "current",
    companionPosition: null,
  });
});

it("handles a stubbed matchMedia returning undefined without throwing", () => {
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => undefined),
  );
  const store = new AppearanceStore(window);
  expect(store.getSnapshot().dark).toBe(false);
  vi.unstubAllGlobals();
});
