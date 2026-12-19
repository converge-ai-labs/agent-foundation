import { afterEach, expect, it, vi } from "vitest";
import {
  readLanguage,
  readLanguagePreference,
  resolveLanguage,
  saveLanguage,
} from "./preferences";
afterEach(() => vi.unstubAllGlobals());

it("follows the browser when no language was selected", () => {
  vi.stubGlobal("localStorage", { getItem: () => null });
  vi.stubGlobal("navigator", {
    languages: ["nl-NL", "zh-CN", "en-US"],
  });
  expect(readLanguagePreference()).toBe("system");
  expect(readLanguage()).toBe("zh-CN");
  expect(resolveLanguage("system")).toBe("zh-CN");

  vi.stubGlobal("navigator", {
    languages: ["nl-NL"],
    language: "nl-NL",
  });
  expect(readLanguage()).toBe("en");
  vi.stubGlobal("navigator", { languages: [], language: "zh-SG" });
  expect(readLanguage()).toBe("zh-CN");
});

it.each([
  ["ja-JP", "ja"],
  ["ko-KR", "ko"],
  ["es-MX", "es"],
  ["pt-BR", "pt-BR"],
  ["pt", "pt-BR"],
  ["pt-PT", "pt-BR"],
  ["de-DE", "de"],
  ["fr-FR", "fr"],
])("resolves browser language %s to %s", (tag, expected) => {
  vi.stubGlobal("localStorage", { getItem: () => null });
  vi.stubGlobal("navigator", { languages: [tag, "en-US"] });
  expect(readLanguage()).toBe(expected);
});

it("restores explicit choices and can return to browser language", () => {
  const getItem = vi.fn().mockReturnValue("en");
  const setItem = vi.fn();
  vi.stubGlobal("localStorage", { getItem, setItem });
  vi.stubGlobal("navigator", { languages: ["zh-CN"] });
  expect(readLanguagePreference()).toBe("en");
  expect(readLanguage()).toBe("en");
  getItem.mockReturnValue("zh-CN");
  expect(readLanguage()).toBe("zh-CN");
  getItem.mockReturnValue("nl-NL");
  expect(readLanguagePreference()).toBe("system");
  expect(readLanguage()).toBe("zh-CN");
  saveLanguage("system");
  expect(setItem).toHaveBeenCalledWith("a13n-console-language", "system");
});

it("resolves Hindi browser languages and restores an explicit Hindi choice", () => {
  const getItem = vi.fn().mockReturnValue(null);
  vi.stubGlobal("localStorage", { getItem });
  vi.stubGlobal("navigator", { languages: ["hi-IN", "en-US"] });
  expect(readLanguage()).toBe("hi");
  vi.stubGlobal("navigator", { languages: [], language: "hi" });
  expect(readLanguage()).toBe("hi");
  // Hiligaynon shares the prefix but is a different language.
  vi.stubGlobal("navigator", { languages: ["hil-PH"], language: "hil-PH" });
  expect(readLanguage()).toBe("en");

  vi.stubGlobal("navigator", { languages: ["zh-CN"] });
  getItem.mockReturnValue("hi");
  expect(readLanguagePreference()).toBe("hi");
  expect(readLanguage()).toBe("hi");
});

it("keeps working when storage is unavailable", () => {
  vi.stubGlobal("navigator", { languages: ["zh-CN"] });
  vi.stubGlobal("localStorage", {
    getItem: () => {
      throw new Error("denied");
    },
    setItem: () => {
      throw new Error("denied");
    },
  });
  expect(readLanguage()).toBe("zh-CN");
  expect(() => saveLanguage("zh-CN")).not.toThrow();
});
