import {
  isThemeRef,
  isThemeSelection,
  type ThemeRef,
  type ThemeSelection,
} from "a13n-ui/themes";

export const sizeRules = {
  navigation: { default: 13, min: 12, max: 16 },
  interface: { default: 14, min: 12, max: 16 },
  conversation: { default: 15, min: 14, max: 20 },
  composer: { default: 16, min: 14, max: 20 },
  code: { default: 12, min: 11, max: 18 },
  terminal: { default: 13, min: 11, max: 20 },
} as const;
export type SizeRegion = keyof typeof sizeRules;
export type Theme = "light" | "dark" | "system";
export type TerminalThemeSelection = "system" | ThemeRef;
export type CompanionSelection = "current" | "default" | `${string}:${string}`;
export type CompanionPosition = { x: number; y: number };
export function isCompanionSelection(
  value: unknown,
): value is CompanionSelection {
  if (value === "current" || value === "default") return true;
  if (typeof value !== "string") return false;
  const ids = value.split(":");
  return (
    ids.length === 2 &&
    ids.every(
      (id) => id.length <= 64 && /^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$/.test(id),
    )
  );
}
export type Appearance = {
  companion: CompanionSelection;
  companionPosition: CompanionPosition | null;
  version: 1;
  theme: ThemeSelection;
  systemLightTheme: ThemeRef;
  systemDarkTheme: ThemeRef;
  terminalTheme: TerminalThemeSelection;
  sizes: Record<SizeRegion, number>;
};
export const regions = Object.keys(sizeRules) as SizeRegion[];

export function defaultAppearance(): Appearance {
  return {
    version: 1,
    companion: "current",
    companionPosition: null,
    theme: "default",
    systemLightTheme: "core:light",
    systemDarkTheme: "core:dark",
    terminalTheme: "system",
    sizes: Object.fromEntries(
      regions.map((key) => [key, sizeRules[key].default]),
    ) as Appearance["sizes"],
  };
}

export function validSize(region: SizeRegion, value: unknown): value is number {
  const { min, max } = sizeRules[region];
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    value >= min &&
    value <= max
  );
}

function isMode(value: unknown): value is Theme {
  return value === "light" || value === "dark" || value === "system";
}

export function normalizeTerminalTheme(
  value: unknown,
): TerminalThemeSelection | null {
  if (value === "system") return "system";
  if (value === "light") return "core:light";
  if (value === "dark") return "core:dark";
  if (isThemeRef(value)) return value;
  return null;
}

export function parseAppearance(raw: string | null): Appearance {
  const result = defaultAppearance();
  if (raw === null) return result;
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return result;
  }
  if (
    !value ||
    typeof value !== "object" ||
    !("version" in value) ||
    value.version !== 1
  )
    return result;

  const record = value as Record<string, unknown>;
  if (isCompanionSelection(record.companion))
    result.companion = record.companion;
  const pos = record.companionPosition;
  if (
    pos &&
    typeof pos === "object" &&
    "x" in pos &&
    "y" in pos &&
    typeof pos.x === "number" &&
    Number.isFinite(pos.x) &&
    typeof pos.y === "number" &&
    Number.isFinite(pos.y)
  )
    result.companionPosition = { x: pos.x, y: pos.y };
  const legacySkin = record.skin;
  if (isThemeRef(legacySkin)) {
    result.theme = legacySkin;
  } else if (isThemeSelection(record.theme)) {
    result.theme = record.theme;
  } else if (isMode(record.theme)) {
    if (record.theme === "dark") result.theme = "core:dark";
    else if (record.theme === "system") result.theme = "system";
    else if (legacySkin === "core") result.theme = "core:light";
    else result.theme = "default";
  }
  if (isThemeRef(record.systemLightTheme))
    result.systemLightTheme = record.systemLightTheme;
  if (isThemeRef(record.systemDarkTheme))
    result.systemDarkTheme = record.systemDarkTheme;
  const terminalTheme = normalizeTerminalTheme(record.terminalTheme);
  if (terminalTheme) result.terminalTheme = terminalTheme;
  if (record.sizes && typeof record.sizes === "object") {
    for (const region of regions) {
      const size = (record.sizes as Record<string, unknown>)[region];
      if (validSize(region, size)) result.sizes[region] = size;
    }
  }
  return result;
}
