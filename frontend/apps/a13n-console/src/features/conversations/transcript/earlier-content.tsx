import { Button } from "a13n-ui";
import { useId, useLayoutEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import type { ViewLevel } from "../api";
import type { useRunHistory } from "../run-history";
import { useEarlierBoundary } from "./earlier-boundary";
import styles from "./transcript.module.css";

/** One bounded window of older Items within a Run. */
export function EarlierContent({
  history,
  level,
  first,
  preservePosition,
}: {
  history: ReturnType<typeof useRunHistory>;
  level: ViewLevel;
  first: number;
  preservePosition: () => () => void;
}) {
  const { t } = useTranslation();
  const errorId = useId();
  const restore = useRef<(() => void) | undefined>(undefined);
  const { earlier, read } = history;
  useLayoutEffect(() => {
    restore.current?.();
    restore.current = undefined;
  }, [read.data]);
  const { marker, start } = useEarlierBoundary(
    level === "chat" && first > 1,
    earlier.isPending
      ? "busy"
      : earlier.isError || read.isFetching
        ? "blocked"
        : "ready",
    earlier.variables,
    () =>
      history.loadEarlier(first, () => {
        restore.current = preservePosition();
      }),
  );
  if (first <= 1) return null;
  return (
    <div ref={marker} className={styles.earlierRuns}>
      <span id={errorId} role="status" className={styles.earlierContentError}>
        {earlier.isError && t("Could not load earlier content.")}
      </span>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className={styles.earlierRunsAction}
        aria-describedby={earlier.isError ? errorId : undefined}
        loading={earlier.isPending}
        disabled={read.isFetching}
        onClick={start}
      >
        {earlier.isError ? t("Retry") : t("Load earlier content")}
      </Button>
    </div>
  );
}
