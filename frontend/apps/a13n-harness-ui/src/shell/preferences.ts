export const preferenceStorageKey = (key: string) => `a13n-harness-ui.${key}`;

export function readPreference(key: string, fallback: string) {
  try {
    return localStorage.getItem(preferenceStorageKey(key)) ?? fallback;
  } catch {
    return fallback;
  }
}
export function writePreference(key: string, value: string) {
  try {
    localStorage.setItem(preferenceStorageKey(key), value);
  } catch {
    /* Browser preferences are optional. */
  }
}
