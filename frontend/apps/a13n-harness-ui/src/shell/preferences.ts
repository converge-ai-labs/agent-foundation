export const preferenceStorageKey = (key: string) => `a13n-harness-ui.${key}`;

export function readPreference(
  key: string,
  fallback: string,
  scope: "local" | "session" = "local",
) {
  try {
    const storage = scope === "session" ? sessionStorage : localStorage;
    return storage.getItem(preferenceStorageKey(key)) ?? fallback;
  } catch {
    return fallback;
  }
}
export function writePreference(
  key: string,
  value: string,
  scope: "local" | "session" = "local",
) {
  try {
    const storage = scope === "session" ? sessionStorage : localStorage;
    storage.setItem(preferenceStorageKey(key), value);
    return true;
  } catch {
    return false;
  }
}
