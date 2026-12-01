import { formatCount, splitDuration, type DurationBase } from "a13n-ui";
import type { TFunction } from "i18next";
export { formatBytes, formatCount } from "a13n-ui";

export function formatDurationHuman(
  value: number,
  base: DurationBase,
  t: TFunction,
  locale?: string,
) {
  const { negative, parts } = splitDuration(value, base);
  if (!parts.length) return "—";
  const text = parts.map(({ unit, count }) => {
    if (unit === "ms")
      return t("{{value}} ms", { value: formatCount(count, locale) });
    const label =
      unit === "d"
        ? t("{{count}} days", { count })
        : unit === "hr"
          ? t("{{count}} hours", { count })
          : unit === "min"
            ? t("{{count}} minutes", { count })
            : t("{{count}} seconds", { count });
    return label.replace(String(count), formatCount(count, locale));
  });
  return `${negative ? "−" : ""}${text.join(" ")}`;
}
