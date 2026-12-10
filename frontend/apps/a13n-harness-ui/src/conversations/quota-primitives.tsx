import type { ReactNode } from "react";
import { ArrowClockwise, CaretRight } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { compactObservedTime, quotaTime } from "../setup/subscription-usage";
import { HelpTip } from "../shell/help-tip";
import { SettingsHeader } from "./composer-settings";
import panelStyles from "./composer-settings.module.css";
import styles from "./quota-primitives.module.css";

export const LOW_QUOTA_PERCENT = 20;

export function clampQuotaPercent(value: number): number {
  return Math.max(0, Math.min(100, value));
}

export type QuotaRingItem = {
  id: string;
  label: string;
  remainingPercent: number;
};

export function QuotaRingChip({
  label,
  remainingPercent,
  stale = false,
}: {
  label: string;
  remainingPercent: number;
  stale?: boolean;
}) {
  const remaining = clampQuotaPercent(remainingPercent);
  const percent = Math.round(remaining);
  const low = remaining <= LOW_QUOTA_PERCENT;
  const exhausted = remaining <= 0;
  return (
    <span
      className={styles.ringChip}
      data-low={low || undefined}
      data-exhausted={exhausted || undefined}
      data-stale={stale || undefined}
    >
      <svg className={styles.ring} viewBox="0 0 18 18" aria-hidden="true">
        <circle className={styles.track} cx="9" cy="9" r="6.5" />
        {remaining > 0 && (
          <circle
            className={styles.progress}
            cx="9"
            cy="9"
            r="6.5"
            pathLength="100"
            strokeDasharray="100"
            strokeDashoffset={100 - remaining}
            transform="rotate(-90 9 9)"
          />
        )}
      </svg>
      <span className={styles.ringLabel}>{label}</span>
      <span className={styles.ringPercent}>{percent}%</span>
    </span>
  );
}

export function QuotaSummaryRow({
  groupLabel,
  rings,
  ariaLabel,
  title,
  low = false,
  stale = false,
  onClick,
}: {
  groupLabel?: string;
  rings: readonly QuotaRingItem[];
  ariaLabel: string;
  title?: string;
  low?: boolean;
  stale?: boolean;
  onClick: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={panelStyles.modelControls}>
      <Button
        variant="ghost"
        className={styles.quotaRow}
        data-low={low || undefined}
        data-stale={stale || undefined}
        aria-label={ariaLabel}
        title={title ?? ariaLabel}
        onClick={onClick}
      >
        <span className={styles.quotaSummary}>
          <span className={styles.quotaHeading}>
            <span className={styles.quotaTitle}>{t("Quota")}</span>
            {groupLabel && (
              <span className={styles.quotaGroup}>{groupLabel}</span>
            )}
          </span>
          <span className={styles.quotaRings}>
            {rings.map((ring) => (
              <QuotaRingChip
                key={ring.id}
                label={ring.label}
                remainingPercent={ring.remainingPercent}
                stale={stale}
              />
            ))}
          </span>
        </span>
        <CaretRight aria-hidden className={styles.quotaCaret} />
      </Button>
    </div>
  );
}

export function QuotaMeter({
  label,
  remainingPercent,
  resetAtMs,
  fullWhen100 = false,
}: {
  label: string;
  remainingPercent: number;
  resetAtMs?: number | null;
  fullWhen100?: boolean;
}) {
  const { t } = useTranslation();
  const remaining = clampQuotaPercent(remainingPercent);
  const percent = Math.round(remaining);
  const low = remaining <= LOW_QUOTA_PERCENT;
  const hasReset =
    resetAtMs != null && Number.isFinite(resetAtMs) && resetAtMs > 0;
  return (
    <div className={styles.meter} data-low={low || undefined}>
      <div className={styles.meterHeading}>
        <span>{label}</span>
        <span className={styles.percent}>
          {t("{{percent}}% left", { percent })}
        </span>
      </div>
      <meter
        min={0}
        max={100}
        value={remaining}
        aria-label={t("{{label}} remaining", { label })}
      />
      <span
        className={styles.reset}
        title={hasReset ? quotaTime(resetAtMs) : undefined}
      >
        {hasReset
          ? t("Resets {{time}}", { time: quotaTime(resetAtMs, true) })
          : fullWhen100 && remaining >= 100
            ? t("Full allowance")
            : t("Reset time unavailable")}
      </span>
    </div>
  );
}

export function QuotaFreshness({
  observedAtMs,
  stale = false,
  warningMessage,
}: {
  observedAtMs?: number | null;
  stale?: boolean;
  warningMessage?: string;
}) {
  const { t } = useTranslation();
  const hasObserved =
    observedAtMs != null && Number.isFinite(observedAtMs) && observedAtMs > 0;
  if (!hasObserved && !stale) return null;
  return (
    <div className={styles.freshness}>
      {stale && (
        <span className={styles.warningText}>
          {warningMessage ?? t("Refresh failed; showing last known quota.")}
        </span>
      )}
      {hasObserved && (
        <span title={quotaTime(observedAtMs)}>
          {stale
            ? t("Last observed {{time}}", {
                time: compactObservedTime(observedAtMs),
              })
            : t("Updated {{time}}", {
                time: compactObservedTime(observedAtMs),
              })}
        </span>
      )}
    </div>
  );
}

export function QuotaDetailPanel({
  title,
  helpLabel,
  helpText,
  refreshLabel,
  refreshing = false,
  onRefresh,
  children,
}: {
  title: string;
  helpLabel: string;
  helpText: string;
  refreshLabel: string;
  refreshing?: boolean;
  onRefresh?: () => void;
  children: ReactNode;
}) {
  return (
    <div className={styles.detailPanel}>
      <SettingsHeader
        title={title}
        action={
          <span className={styles.headerActions}>
            <HelpTip label={helpLabel}>{helpText}</HelpTip>
            {onRefresh && (
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={refreshLabel}
                title={refreshLabel}
                loading={refreshing}
                onClick={onRefresh}
              >
                <ArrowClockwise />
              </Button>
            )}
          </span>
        }
      />
      <div className={styles.detailBody}>{children}</div>
    </div>
  );
}
