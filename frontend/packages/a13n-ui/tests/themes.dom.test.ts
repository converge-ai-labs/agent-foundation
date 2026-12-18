import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  BUILTIN_THEMES,
  BUILTIN_THEME_REFS,
  hasThemeBypass,
  isThemeRef,
  normalizeThemeSelection,
  resolveTheme,
  setDocumentFavicon,
  themeText,
  type ThemeEntry,
} from "../src/themes";

describe("shared theme catalog and resolution", () => {
  it("exposes all 11 built-in theme refs with matching CSS declarations", () => {
    expect(BUILTIN_THEMES.map((item) => item.ref)).toEqual([
      ...BUILTIN_THEME_REFS,
    ]);
    const css = readFileSync(
      resolve(__dirname, "../src/styles/skins.css"),
      "utf8",
    );
    expect(css).toContain('[data-terminal-skin^="core:"]');
    for (const ref of BUILTIN_THEME_REFS) {
      if (ref === "core:light" || ref === "core:dark") continue;
      expect(css).toContain(`[data-skin="${ref}"]`);
      expect(css).toContain(`[data-terminal-skin="${ref}"]`);
    }
    expect(css).toContain("--background: #282a36;");
    expect(css).toContain("--primary: #bd93f9;");
    expect(css).toContain("--chart-1: var(--signal);");
  });

  it("localizes theme controls and descriptions while preserving preset names", () => {
    const forbidden = /\b(?:vs\s*code|github)\b/i;
    for (const item of BUILTIN_THEMES) {
      if (item.ref !== "core:light" && item.ref !== "core:dark") {
        expect(typeof item.label).toBe("string");
      }
      for (const locale of [
        "en",
        "zh-CN",
        "hi",
        "ja",
        "ko",
        "es",
        "pt-BR",
        "de",
        "fr",
      ]) {
        const label = themeText(item.label, locale);
        const description = themeText(item.description ?? "", locale);
        expect(label).not.toMatch(forbidden);
        expect(description).not.toMatch(forbidden);
        if (locale === "en") continue;
        if (typeof item.label !== "string") {
          expect(label).not.toBe(themeText(item.label));
        }
        expect(description).toBeTruthy();
        expect(description).not.toBe(themeText(item.description ?? ""));
      }
    }
  });

  it("normalizes current and legacy theme selections", () => {
    expect(normalizeThemeSelection("light")).toBe("core:light");
    expect(normalizeThemeSelection("dark")).toBe("core:dark");
    expect(normalizeThemeSelection("core")).toBe("default");
    expect(normalizeThemeSelection("system")).toBe("system");
    expect(normalizeThemeSelection("core:dracula")).toBe("core:dracula");
    expect(normalizeThemeSelection("acme.brand:ocean")).toBe(
      "acme.brand:ocean",
    );
    expect(normalizeThemeSelection("INVALID")).toBeNull();
    expect(isThemeRef("acme.skin:night_owl")).toBe(true);
    expect(isThemeRef(`${"a".repeat(128)}:${"b".repeat(64)}`)).toBe(true);
    expect(isThemeRef(`${"a".repeat(129)}:b`)).toBe(false);
    expect(isThemeRef(`a:${"b".repeat(65)}`)).toBe(false);
    expect(isThemeRef("../bad:theme")).toBe(false);
  });

  it("resolves base core themes without setting data-skin", () => {
    const light = resolveTheme({
      selection: "core:light",
      systemPrefersDark: true,
    });
    expect(light.entry.ref).toBe("core:light");
    expect(light.dark).toBe(false);
    expect(light.skinAttr).toBeNull();

    const dark = resolveTheme({
      selection: "core:dark",
      systemPrefersDark: false,
    });
    expect(dark.entry.ref).toBe("core:dark");
    expect(dark.dark).toBe(true);
    expect(dark.skinAttr).toBeNull();
  });

  it("pairs configurable light and dark themes in system mode", () => {
    const day = resolveTheme({
      selection: "system",
      systemLight: "core:paper",
      systemDark: "core:dracula",
      systemPrefersDark: false,
    });
    expect(day.entry.ref).toBe("core:paper");
    expect(day.dark).toBe(false);
    expect(day.skinAttr).toBe("core:paper");
    expect(day.followingSystem).toBe(true);

    const night = resolveTheme({
      selection: "system",
      systemLight: "core:paper",
      systemDark: "core:dracula",
      systemPrefersDark: true,
    });
    expect(night.entry.ref).toBe("core:dracula");
    expect(night.dark).toBe(true);
    expect(night.skinAttr).toBe("core:dracula");
  });

  it("respects defaultRef, adaptive plugin themes, and bypass", () => {
    const pluginTheme: ThemeEntry = {
      ref: "acme:adaptive",
      appId: "acme",
      appName: "Acme",
      id: "adaptive",
      label: "Acme Adaptive",
      appearance: "both",
      preview: ["#ffffff", "#111111"],
      stylesheetUrl: "/assets/adaptive.css",
    };
    const themes = [...BUILTIN_THEMES, pluginTheme];

    const fromDefault = resolveTheme({
      selection: "default",
      defaultRef: "acme:adaptive",
      systemPrefersDark: true,
      themes,
    });
    expect(fromDefault.entry.ref).toBe("acme:adaptive");
    expect(fromDefault.dark).toBe(true);
    expect(fromDefault.skinAttr).toBe("acme:adaptive");

    const bypassed = resolveTheme({
      selection: "core:dracula",
      systemPrefersDark: false,
      themes,
      bypassActive: true,
    });
    expect(bypassed.entry.ref).toBe("core:light");
    expect(bypassed.skinAttr).toBeNull();
    expect(bypassed.bypassActive).toBe(true);

    expect(hasThemeBypass("?theme=core")).toBe(true);
    expect(hasThemeBypass("?skin=core")).toBe(true);
    expect(hasThemeBypass("?theme=dracula")).toBe(false);
  });

  it("resolves localized theme text and updates favicon MIME type cleanly", () => {
    expect(
      themeText({ en: "Default Light", "zh-CN": "默认浅色" }, "zh-CN"),
    ).toBe("默认浅色");
    expect(themeText({ en: "Default Light" }, "hi")).toBe("Default Light");

    const link = document.createElement("link");
    link.id = "a13n-favicon";
    link.rel = "icon";
    link.type = "image/svg+xml";
    document.head.append(link);
    try {
      setDocumentFavicon(document, "/assets/icon.png", "/logo.svg");
      expect(link.getAttribute("type")).toBeNull();
      setDocumentFavicon(document, "/logo.svg", "/logo.svg");
      expect(link.type).toBe("image/svg+xml");
    } finally {
      link.remove();
    }
  });
});
