import {
  fallbackLanguage,
  isLanguagePreference,
  matchBrowserLanguage,
  type DisplayLanguage,
  type LanguagePreference,
} from "./locales";

const key = "a13n-harness-ui.language";

export function readLanguagePreference(): LanguagePreference {
  try {
    const value = localStorage.getItem(key);
    return isLanguagePreference(value) ? value : "system";
  } catch {
    return "system";
  }
}

export function resolveLanguage(
  preference: LanguagePreference,
): DisplayLanguage {
  if (preference !== "system") return preference;
  const languages =
    typeof navigator === "undefined"
      ? []
      : navigator.languages?.length
        ? navigator.languages
        : [navigator.language];
  for (const language of languages) {
    const match = matchBrowserLanguage(language);
    if (match) return match;
  }
  return fallbackLanguage;
}

export function readLanguage(): DisplayLanguage {
  return resolveLanguage(readLanguagePreference());
}

export function saveLanguage(preference: LanguagePreference): void {
  try {
    localStorage.setItem(key, preference);
  } catch {
    /* The selected language still applies until this page is reloaded. */
  }
}
