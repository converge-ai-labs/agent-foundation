import Decimal from "decimal.js-light";
import type { TFunction } from "i18next";

// Conversions happen in the wire unit, not in binary floating point. The
// precision covers every safe wire integer and exact IEC subdivisions.
const Exact = Decimal.clone({ precision: 80 });
const byteDisplayUnits = [
  "B",
  "KiB",
  "MiB",
  "GiB",
  "TiB",
  "PiB",
  "EiB",
] as const;
export const byteUnits = ["B", "KiB", "MiB", "GiB", "TiB"] as const;
export const durationUnits = ["ms", "s", "min", "hr", "d"] as const;
export type ByteUnit = (typeof byteUnits)[number];
export type DurationUnit = (typeof durationUnits)[number];
export type ByteBase = "bytes" | "mib";
export type DurationBase = "milliseconds" | "seconds" | "minutes";

const byteFactors = Object.fromEntries(
  byteDisplayUnits.map((unit, index) => [unit, 1024 ** index]),
) as Record<(typeof byteDisplayUnits)[number], number>;
const durationFactors: Record<DurationUnit, number> = {
  ms: 1,
  s: 1000,
  min: 60_000,
  hr: 3_600_000,
  d: 86_400_000,
};
const byteBaseUnits = { bytes: "B", mib: "MiB" } as const;
const durationBaseUnits = {
  milliseconds: "ms",
  seconds: "s",
  minutes: "min",
} as const;

export type QuantityParts<U extends string> = { amount: string; unit: U };
export type ComposedQuantity =
  | { value: number; valid: true; integer: boolean }
  | { value: undefined; valid: false; integer: false };

function compose(
  amount: string,
  factor: number,
  base: number,
): ComposedQuantity {
  // Bound the decimal precision we accept before converting to a JS number.
  if (
    amount.length <= 64 &&
    /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(amount)
  ) {
    try {
      const normalized = amount.replace(/^\+/, "").replace(/\.(?=e|$)/i, "");
      const result = new Exact(normalized).times(factor).div(base);
      const value = result.toNumber();
      if (
        Number.isFinite(value) &&
        (!result.isInteger() || Number.isSafeInteger(value))
      ) {
        // Check the decimal wire value against the original multiplication,
        // including divisions that cannot terminate in base 10.
        const original = new Exact(normalized).times(factor);
        if (new Exact(value).times(base).eq(original)) {
          return { value, valid: true, integer: result.isInteger() };
        }
      }
    } catch {
      // Unrepresentable input is invalid, not a different wire value.
    }
  }
  return { value: undefined, valid: false, integer: false };
}

function decompose<U extends string>(
  raw: number,
  base: U,
  allowed: readonly U[],
  factors: Record<U, number>,
): QuantityParts<U> {
  if (!Number.isFinite(raw)) return { amount: "", unit: allowed[0] ?? base };
  if (raw === 0)
    return {
      amount: "0",
      unit: allowed.includes(base) ? base : (allowed[0] ?? base),
    };
  const original = new Exact(raw).times(factors[base]);
  const ordered = [...allowed].sort(
    (left, right) => factors[right] - factors[left],
  );
  for (const unit of ordered) {
    const amount = original.div(factors[unit]);
    if (
      amount.abs().gte(1) &&
      amount.times(4).isInteger() &&
      amount.times(factors[unit]).eq(original)
    ) {
      return { amount: amount.toFixed(), unit };
    }
  }
  // Prefer the wire unit to long decimal tails. A restricted picker may only
  // include larger units; keep one only if it can express the value exactly.
  if (!allowed.includes(base)) {
    for (const unit of ordered) {
      const amount = original.div(factors[unit]);
      if (amount.times(factors[unit]).eq(original))
        return { amount: amount.toFixed(), unit };
    }
  }
  return { amount: String(raw), unit: base };
}

export function decomposeBytes(
  raw: number,
  base: ByteBase,
  allowed: readonly ByteUnit[] = byteUnits,
) {
  return decompose(raw, byteBaseUnits[base], allowed, byteFactors);
}

export function decomposeDuration(
  raw: number,
  base: DurationBase,
  allowed: readonly DurationUnit[] = durationUnits,
) {
  return decompose(raw, durationBaseUnits[base], allowed, durationFactors);
}

export function composeBytes(amount: string, unit: ByteUnit, base: ByteBase) {
  return compose(amount, byteFactors[unit], byteFactors[byteBaseUnits[base]]);
}

export function composeDuration(
  amount: string,
  unit: DurationUnit,
  base: DurationBase,
) {
  return compose(
    amount,
    durationFactors[unit],
    durationFactors[durationBaseUnits[base]],
  );
}

export function composeNumber(amount: string) {
  return compose(amount, 1, 1);
}

function parse<U extends string>(
  text: string,
  aliases: ReadonlyMap<string, U>,
): QuantityParts<U> | undefined {
  const match = text.trim().match(/^([+-]?(?:\d+\.?\d*|\.\d+))\s*([^\d\s]+)$/u);
  const unit = match && aliases.get(match[2].toLowerCase());
  return match && unit ? { amount: match[1], unit } : undefined;
}

const byteAliases = new Map<string, ByteUnit>([
  ["b", "B"],
  ["byte", "B"],
  ["bytes", "B"],
  ["k", "KiB"],
  ["kb", "KiB"],
  ["kib", "KiB"],
  ["m", "MiB"],
  ["mb", "MiB"],
  ["mib", "MiB"],
  ["g", "GiB"],
  ["gb", "GiB"],
  ["gib", "GiB"],
  ["t", "TiB"],
  ["tb", "TiB"],
  ["tib", "TiB"],
]);
const durationAliases = new Map<string, DurationUnit>([
  ["ms", "ms"],
  ["millisecond", "ms"],
  ["milliseconds", "ms"],
  ["毫秒", "ms"],
  ["s", "s"],
  ["sec", "s"],
  ["second", "s"],
  ["seconds", "s"],
  ["秒", "s"],
  ["m", "min"],
  ["min", "min"],
  ["minute", "min"],
  ["minutes", "min"],
  ["分钟", "min"],
  ["h", "hr"],
  ["hr", "hr"],
  ["hour", "hr"],
  ["hours", "hr"],
  ["小时", "hr"],
  ["d", "d"],
  ["day", "d"],
  ["days", "d"],
  ["天", "d"],
]);

export function parseByteInput(text: string) {
  return parse(text, byteAliases);
}

export function parseDurationInput(text: string) {
  return parse(text, durationAliases);
}

type UnitBounds = {
  min?: number;
  max?: number;
  value?: number;
  defaultValue?: number;
};

function available<U extends string>(
  units: readonly U[],
  base: U,
  factors: Record<U, number>,
  values: UnitBounds,
  omit?: U,
): U[] {
  const { min, max, value, defaultValue } = values;
  const withinMax = (unit: U) =>
    max === undefined || factors[unit] <= max * factors[base];
  const needed = [value, defaultValue].flatMap((raw) =>
    raw == null || raw === 0 ? [] : [decompose(raw, base, units, factors).unit],
  );
  const result = units.filter(
    (unit) => needed.includes(unit) || (unit !== omit && withinMax(unit)),
  );
  return result.length ? result : [units[0] ?? base];
}

export function availableByteUnits(
  base: ByteBase,
  bounds: UnitBounds,
  units: readonly ByteUnit[] = byteUnits,
) {
  return available(units, byteBaseUnits[base], byteFactors, bounds);
}

export function availableDurationUnits(
  base: DurationBase,
  bounds: UnitBounds,
  units: readonly DurationUnit[] = durationUnits,
) {
  const omitMs =
    base !== "milliseconds" || (bounds.min !== undefined && bounds.min >= 1000);
  // A seconds/minutes wire value never needs milliseconds for exactness.
  const candidates =
    base === "milliseconds" ? units : units.filter((unit) => unit !== "ms");
  return available(
    candidates,
    durationBaseUnits[base],
    durationFactors,
    bounds,
    omitMs ? "ms" : undefined,
  );
}

function placeholder<U extends string>(
  raw: number,
  base: U,
  unit: U,
  factors: Record<U, number>,
  locale?: string,
) {
  const amount = new Exact(raw).times(factors[base]).div(factors[unit]);
  const rounded = amount.toDecimalPlaces(4);
  return `${rounded.eq(amount) ? "" : "≈"}${formatCount(rounded.toNumber(), locale)}`;
}

export function bytePlaceholder(
  raw: number,
  base: ByteBase,
  unit: ByteUnit,
  locale?: string,
) {
  return placeholder(raw, byteBaseUnits[base], unit, byteFactors, locale);
}

export function durationPlaceholder(
  raw: number,
  base: DurationBase,
  unit: DurationUnit,
  locale?: string,
) {
  return placeholder(
    raw,
    durationBaseUnits[base],
    unit,
    durationFactors,
    locale,
  );
}

export function formatCount(value: number, locale?: string) {
  return new Intl.NumberFormat(locale, { maximumSignificantDigits: 21 }).format(
    value,
  );
}

export function formatBytes(bytes: number, locale?: string) {
  if (!Number.isFinite(bytes)) return "—";
  const unit =
    [...byteDisplayUnits]
      .reverse()
      .find((candidate) => Math.abs(bytes) >= byteFactors[candidate]) ?? "B";
  const amount = new Exact(bytes).div(byteFactors[unit]).toDecimalPlaces(2);
  return `${formatCount(amount.toNumber(), locale)} ${unit}`;
}

export function formatDurationHuman(
  value: number,
  base: DurationBase,
  t: TFunction,
  locale?: string,
) {
  if (!Number.isFinite(value)) return "—";
  const total = new Exact(value).times(
    durationFactors[durationBaseUnits[base]],
  );
  let remaining = total.abs();
  const parts: string[] = [];
  for (const unit of ["d", "hr", "min", "s"] as const) {
    const factor = durationFactors[unit];
    // Seconds-based settings can admit sub-second fractions; spell those out
    // in seconds, since ms is not a selectable unit for those settings.
    const amount =
      unit === "s" && base !== "milliseconds"
        ? remaining.div(factor)
        : remaining.idiv(factor);
    if (amount.isZero()) continue;
    remaining = remaining.minus(amount.times(factor));
    const count = amount.toNumber();
    const text =
      unit === "d"
        ? t("{{count}} days", { count })
        : unit === "hr"
          ? t("{{count}} hours", { count })
          : unit === "min"
            ? t("{{count}} minutes", { count })
            : t("{{count}} seconds", { count });
    // i18next uses the numeric count to choose the plural form.
    parts.push(text.replace(String(count), formatCount(count, locale)));
  }
  if (!remaining.isZero())
    parts.push(
      t("{{value}} ms", { value: formatCount(remaining.toNumber(), locale) }),
    );
  return `${total.lt(0) ? "−" : ""}${parts.join(" ") || t("{{count}} seconds", { count: 0 })}`;
}
