import { useEffect, useRef, useState } from "react";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import styles from "./refresh-indicator.module.css";

const PILL_DELAY_MS = 200;
const MIN_DWELL_MS = 400;
const SLOW_DELAY_MS = 4000;

export function RefreshIndicator({
  active,
  reconnecting = false,
  retry,
}: {
  active: boolean;
  reconnecting?: boolean;
  retry?: () => void;
}) {
  const { t } = useTranslation();
  const [showPill, setShowPill] = useState(false);
  const [slow, setSlow] = useState(false);
  const shownAt = useRef<number | null>(null);

  useEffect(() => {
    if (active) {
      const pillTimer = setTimeout(() => {
        shownAt.current = Date.now();
        setShowPill(true);
      }, PILL_DELAY_MS);
      const slowTimer = setTimeout(() => setSlow(true), SLOW_DELAY_MS);
      return () => {
        clearTimeout(pillTimer);
        clearTimeout(slowTimer);
      };
    }

    setSlow(false);
    if (shownAt.current === null) {
      setShowPill(false);
      return;
    }
    const elapsed = Date.now() - shownAt.current;
    const remaining = Math.max(0, MIN_DWELL_MS - elapsed);
    if (remaining === 0) {
      shownAt.current = null;
      setShowPill(false);
      return;
    }
    const dwellTimer = setTimeout(() => {
      shownAt.current = null;
      setShowPill(false);
    }, remaining);
    return () => clearTimeout(dwellTimer);
  }, [active]);

  if (!active && !showPill) return null;

  const label = slow
    ? reconnecting
      ? t("Still reconnecting…")
      : t("Still refreshing…")
    : reconnecting
      ? t("Reconnecting…")
      : t("Refreshing…");

  return (
    <div className={styles.root} data-refresh-indicator="">
      {active && <div className={styles.hairline} aria-hidden="true" />}
      {showPill && (
        <div
          className={styles.pill}
          role="status"
          aria-live="polite"
          data-slow={slow || undefined}
        >
          <span className={styles.dot} aria-hidden="true" />
          <span className={styles.label}>{label}</span>
          {slow && retry && (
            <Button
              variant="ghost"
              size="sm"
              className={styles.retry}
              onClick={retry}
            >
              {t("Retry")}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
