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

export function Cadence({ rule }: { rule: Rule }) {
  const { t } = useTranslation();
  if (rule.kind === "cron")
    return (
      <>
        <code>{rule.expression}</code>
        <span className={styles.secondary}>{rule.timezone}</span>
      </>
    );
  if (rule.kind === "once") return <>{t("One-time")}</>;
  const seconds = rule.interval_seconds;
  return (
    <>
      {seconds % 86400 === 0
        ? t("Every {{count, number}} days", { count: seconds / 86400 })
        : seconds % 3600 === 0
          ? t("Every {{count, number}} hours", { count: seconds / 3600 })
          : seconds % 60 === 0
            ? t("Every {{count, number}} minutes", { count: seconds / 60 })
            : t("Every {{count, number}} seconds", { count: seconds })}
    </>
  );
}
