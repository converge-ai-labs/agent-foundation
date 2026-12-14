import type { TFunction } from "i18next";
import { CalendarBlank, ClockClockwise, Repeat } from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import type { Rule } from "./queries";
import styles from "./schedules.module.css";

export function fireTime(
  value: string,
  locale: string,
  timezone?: string,
  year = false,
) {
  return new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: timezone,
    ...(year ? { year: "numeric" } : {}),
  }).format(new Date(value));
}

export function relativeFireTime(
  value: string,
  locale: string,
  now = Date.now(),
): string | null {
  const target = new Date(value).getTime();
  if (!Number.isFinite(target)) return null;
  const diffSeconds = Math.round((target - now) / 1000);
  if (diffSeconds <= 0) return null;
  const formatter = new Intl.RelativeTimeFormat(locale, {
    numeric: "auto",
    style: "long",
  });
  if (diffSeconds < 60) return formatter.format(1, "minute");
  const diffMinutes = Math.round(diffSeconds / 60);
  if (diffMinutes < 60) return formatter.format(diffMinutes, "minute");
  const diffHours = Math.round(diffSeconds / 3600);
  if (diffHours < 24) return formatter.format(diffHours, "hour");
  const diffDays = Math.round(diffSeconds / 86400);
  if (diffDays < 30) return formatter.format(diffDays, "day");
  const diffMonths = Math.round(diffDays / 30);
  if (diffMonths < 12) return formatter.format(diffMonths, "month");
  return formatter.format(Math.round(diffDays / 365), "year");
}

function numberField(field: string, min: number, max: number): number | null {
  if (!/^\d{1,2}$/.test(field)) return null;
  const value = Number(field);
  return value >= min && value <= max ? value : null;
}

function evenStep(field: string, period: number): number | null {
  if (field === "*") return 1;
  if (!field.startsWith("*/")) return null;
  const step = numberField(field.slice(2), 1, period - 1);
  return step !== null && period % step === 0 ? step : null;
}

// Describe simple rules only. The server owns cron validation and next-fire calculation.
export function describeCron(expression: string, locale: string, t: TFunction) {
  const fields = expression.trim().split(/\s+/);
  if (fields.length !== 5) return null;
  const [min, hour, day, month, weekday] = fields;
  if (month !== "*") return null;
  const minute = numberField(min, 0, 59);
  if (day === "*" && weekday === "*") {
    if (hour === "*") {
      const step = evenStep(min, 60);
      if (step !== null)
        return step === 1
          ? t("Every minute")
          : t("Every {{count, number}} minutes", { count: step });
      if (minute === 0) return t("Every hour");
      if (minute !== null) {
        const mm = new Intl.NumberFormat(locale, {
          minimumIntegerDigits: 2,
        }).format(minute);
        return t("Hourly at :{{minute}}", { minute: mm });
      }
    }
    const step = evenStep(hour, 24);
    if (minute === 0 && step !== null)
      return step === 1
        ? t("Every hour")
        : t("Every {{count, number}} hours", { count: step });
  }
  const fixedHour = numberField(hour, 0, 23);
  if (minute === null || fixedHour === null) return null;
  // The numbers are a wall-clock time in the rule's zone, not a UTC instant to convert.
  const time = new Intl.DateTimeFormat(locale, {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(2026, 0, 4, fixedHour, minute)));
  if (day !== "*") {
    const date = numberField(day, 1, 31);
    return date !== null && weekday === "*"
      ? t("Monthly on day {{day, number}} at {{time}}", { day: date, time })
      : null;
  }
  if (weekday === "*") return t("Daily at {{time}}", { time });
  if (weekday === "1-5") return t("Weekdays at {{time}}", { time });
  const parsed = weekday.split(",").map((field) => {
    const value = numberField(field, 0, 7);
    return value === 7 ? 0 : value;
  });
  if (parsed.some((value) => value === null)) return null;
  const days = [...new Set(parsed.filter((value) => value !== null))].sort(
    (a, b) => a - b,
  );
  if (days.join() === "0,6") return t("Weekends at {{time}}", { time });
  const weekdayNames = new Intl.DateTimeFormat(locale, {
    weekday: days.length === 1 ? "long" : "short",
    timeZone: "UTC",
  });
  const names = days.map((value) =>
    weekdayNames.format(new Date(Date.UTC(2026, 0, 4 + value))),
  );
  if (days.length === 1)
    return t("{{day}}s at {{time}}", { day: names[0], time });
  return t("{{days}} at {{time}}", {
    days: new Intl.ListFormat(locale, { type: "unit" }).format(names),
    time,
  });
}

export function Cadence({
  rule,
  compact = false,
  detail = false,
}: {
  rule: Rule;
  compact?: boolean;
  detail?: boolean;
}) {
  const { t, i18n } = useTranslation();
  if (rule.kind === "cron") {
    const label = describeCron(
      rule.expression,
      i18n.resolvedLanguage ?? "en",
      t,
    );
    return (
      <span
        className={styles.cadenceItem}
        title={[rule.expression, rule.timezone].filter(Boolean).join("\n")}
      >
        <Repeat
          size={compact ? 12 : 14}
          className={styles.cadenceIcon}
          data-kind="cron"
          aria-hidden="true"
        />
        <span className={styles.cronCadence}>
          {label ? (
            <span className={styles.cadenceText}>{label}</span>
          ) : (
            <code>{rule.expression}</code>
          )}
          {!compact && (rule.timezone || (detail && label)) && (
            <span className={styles.cadenceMeta}>
              {detail && label && <code>{rule.expression}</code>}
              {rule.timezone && (
                <span className={styles.secondary}>{rule.timezone}</span>
              )}
            </span>
          )}
        </span>
      </span>
    );
  }
  if (rule.kind === "once")
    return (
      <span className={styles.cadenceItem}>
        <CalendarBlank
          size={compact ? 12 : 14}
          className={styles.cadenceIcon}
          data-kind="once"
          aria-hidden="true"
        />
        <span className={styles.cadenceText}>{t("One-time")}</span>
      </span>
    );
  const seconds = rule.interval_seconds;
  const intervalText =
    seconds % 86400 === 0
      ? t("Every {{count, number}} days", { count: seconds / 86400 })
      : seconds % 3600 === 0
        ? t("Every {{count, number}} hours", { count: seconds / 3600 })
        : seconds % 60 === 0
          ? t("Every {{count, number}} minutes", { count: seconds / 60 })
          : t("Every {{count, number}} seconds", { count: seconds });
  return (
    <span className={styles.cadenceItem}>
      <ClockClockwise
        size={compact ? 12 : 14}
        className={styles.cadenceIcon}
        data-kind="interval"
        aria-hidden="true"
      />
      <span className={styles.cadenceText}>{intervalText}</span>
    </span>
  );
}
