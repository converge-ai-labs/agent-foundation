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
export type SkinSelection = "default" | "core" | `${string}:${string}`;
export type Appearance = {
  version: 1;
  theme: Theme;
  terminalTheme: Theme;
  skin: SkinSelection;
  sizes: Record<SizeRegion, number>;
};
export const regions = Object.keys(sizeRules) as SizeRegion[];
const skinPattern =
  /^(?:default|core|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*:[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*)$/;
export function isSkinSelection(value: unknown): value is SkinSelection {
  return (
    typeof value === "string" && value.length <= 129 && skinPattern.test(value)
  );
}
export function defaultAppearance(): Appearance {
  return {
    version: 1,
    theme: "light",
    terminalTheme: "system",
    skin: "default",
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
function isTheme(value: unknown): value is Theme {
  return value === "light" || value === "dark" || value === "system";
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
  if ("theme" in value && isTheme(value.theme)) result.theme = value.theme;
  if ("terminalTheme" in value && isTheme(value.terminalTheme))
    result.terminalTheme = value.terminalTheme;
  if ("skin" in value && isSkinSelection(value.skin)) result.skin = value.skin;
  if ("sizes" in value && value.sizes && typeof value.sizes === "object") {
    for (const region of regions) {
      const size = (value.sizes as Record<string, unknown>)[region];
      if (validSize(region, size)) result.sizes[region] = size;
    }
  }
  return result;
}
