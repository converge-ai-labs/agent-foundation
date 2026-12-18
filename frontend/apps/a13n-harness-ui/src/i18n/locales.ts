// Codes are canonical BCP 47 tags, also used for the document's lang attribute.
// A third entry can match the whole browser language family to a regional catalog.
const locales = [
  ["en", "English"],
  ["zh-CN", "简体中文", "zh"],
  ["hi", "हिन्दी"],
  ["ja", "日本語"],
  ["ko", "한국어"],
  ["es", "Español"],
  ["pt-BR", "Português (Brasil)", "pt"],
  ["de", "Deutsch"],
  ["fr", "Français"],
] as const;

export type DisplayLanguage = (typeof locales)[number][0];
export type LanguagePreference = "system" | DisplayLanguage;
export const fallbackLanguage = "en";

export const languageOptions = locales.map(([value, label]) => ({
  value,
  label,
}));
export const supportedLanguages = locales.map(([code]) => code);

export function isLanguagePreference(
  value: unknown,
): value is LanguagePreference {
  return (
    value === "system" || supportedLanguages.some((code) => code === value)
  );
}

export function matchBrowserLanguage(tag: string): DisplayLanguage | undefined {
  const normalized = tag.toLowerCase();
  const primary = normalized.split("-", 1)[0];
  return (
    locales.find(([code]) => code.toLowerCase() === normalized)?.[0] ??
    locales.find(([code, , prefix = code]) => prefix === primary)?.[0]
  );
}
