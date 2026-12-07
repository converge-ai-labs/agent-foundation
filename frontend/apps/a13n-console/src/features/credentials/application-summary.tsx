import { useTranslation } from "react-i18next";
import { FieldHelp } from "../../shared/forms";
import type { Schema } from "../../shared/api";
import styles from "./credentials.module.css";

const labels = [
  ["applied", "Current version confirmed"],
  ["pending", "Awaiting active synchronization"],
  ["retry", "Awaiting retry"],
  ["on_next_use", "Waiting for next use"],
  ["on_create", "Awaiting Session creation"],
  ["unknown", "Unconfirmed Sessions"],
] as const;

export function ApplicationSummary({
  summary,
  total,
}: {
  total?: number;
  summary: Schema["SessionApplicationSummary"];
}) {
  const { t } = useTranslation();
  const countingRule = t(
    "Counts cover all pages. Each binding version is counted once; it is confirmed only when every selected credential is applied.",
  );
  return (
    <section
      className={total !== undefined ? styles.statusPanel : undefined}
      aria-label={t("All Session bindings")}
    >
      {total !== undefined ? (
        <div className={styles.statusHeading}>
          <h3>{t("Binding status")}</h3>
          <FieldHelp label={t("All Session bindings")}>
            {countingRule}
          </FieldHelp>
        </div>
      ) : (
        <h3>{t("All Session bindings")}</h3>
      )}
      {total !== undefined ? (
        <>
          <div className={styles.total}>
            <strong>{total}</strong> {t("Binding versions")}
          </div>
          <div className={styles.distribution} aria-hidden="true">
            {labels
              .filter(([status]) => summary[status] > 0)
              .map(([status]) => (
                <span
                  key={status}
                  data-status={status}
                  style={{ flexGrow: summary[status] }}
                />
              ))}
          </div>
          {total === 0 && (
            <p className={styles.note}>
              {t("Status counts appear after the first reference.")}
            </p>
          )}
        </>
      ) : (
        <p className={styles.note}>{countingRule}</p>
      )}
      {total !== 0 && (
        <dl
          className={
            total !== undefined ? styles.legend : styles.applicationCounts
          }
        >
          {labels.map(([status, label]) => (
            <div key={status} data-status={status}>
              <dt>{t(label)}</dt>
              <dd>{summary[status]}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}
