import {
  useCallback,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

const INITIAL_FILL_MS = 450;
const INITIAL_FILL_PAGES = 3;

type OpeningRead = { done: Promise<boolean>; cancel: () => void };

/** Fill an underfilled opening only within one deadline, measuring committed pages. */
export function useInitialHistoryFill(
  reader: RefObject<HTMLElement | null>,
  {
    enabled,
    canLoad,
    skip,
    hasEarlier,
    source,
    pageCount,
    earlierCursor,
    load,
  }: {
    enabled: boolean;
    canLoad: boolean;
    skip: boolean;
    hasEarlier: boolean;
    source: string;
    pageCount: number;
    earlierCursor?: string | null;
    load: () => OpeningRead;
  },
) {
  const [settled, setSettled] = useState(false);
  const finished = useRef(false);
  const attempts = useRef(0);
  const timeout = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const pending = useRef<{
    read: OpeningRead;
    pageCount: number;
    earlierCursor?: string | null;
  }>(undefined);
  const cancelRead = useCallback(() => {
    const request = pending.current;
    pending.current = undefined;
    request?.read.cancel();
  }, []);
  const clearDeadline = useCallback(() => {
    clearTimeout(timeout.current);
    timeout.current = undefined;
  }, []);
  const finish = useCallback(() => {
    finished.current = true;
    cancelRead();
    clearDeadline();
    setSettled(true);
  }, [cancelRead, clearDeadline]);
  const measure = useEffectEvent(() => {
    if (finished.current) return;
    if (skip) return finish();
    if (!enabled) return;
    timeout.current ??= setTimeout(finish, INITIAL_FILL_MS);
    if (!canLoad) return;
    const request = pending.current;
    const committed =
      request &&
      (request.pageCount !== pageCount ||
        request.earlierCursor !== earlierCursor);
    if (committed) pending.current = undefined;
    const element = reader.current;
    if (
      !hasEarlier ||
      (element &&
        element.scrollHeight > element.clientHeight + 1 &&
        element.clientHeight > 0)
    )
      return finish();
    if (!element?.clientHeight || pending.current) return;
    if (attempts.current >= INITIAL_FILL_PAGES) return finish();
    attempts.current += 1;
    const read = load();
    const started = { read, pageCount, earlierCursor };
    pending.current = started;
    const noProgress = () => {
      if (pending.current === started) finish();
    };
    // A successful insertion is measured by the next layout effect, not here.
    void read.done.then((inserted) => {
      if (!inserted) noProgress();
    }, noProgress);
  });
  useLayoutEffect(() => clearDeadline, [clearDeadline]);
  useLayoutEffect(() => cancelRead, [cancelRead, source]);
  useLayoutEffect(() => {
    measure();
    const element = reader.current;
    if (
      settled ||
      !enabled ||
      !element ||
      typeof ResizeObserver === "undefined"
    )
      return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [
    reader,
    enabled,
    canLoad,
    skip,
    hasEarlier,
    source,
    pageCount,
    earlierCursor,
    settled,
  ]);
  return settled;
}
import { Button, LogoAnimation } from "a13n-ui";
import { useTranslation } from "../i18n";
import styles from "./opening.module.css";

// Only the first observation gates presentation. Refreshes must not hide the
// transcript, recreate the editor, or take focus away from an authored draft.
export function useInitialReady(ready: boolean) {
  const [revealed, setRevealed] = useState(false);
  useLayoutEffect(() => {
    if (ready) setRevealed(true);
  }, [ready]);
  return revealed || ready;
}

export function ConversationOpening({
  ready,
  label,
  onContinue,
  children,
}: {
  ready: boolean;
  label: string;
  onContinue: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (ready) return;
    const timer = setTimeout(() => setSlow(true), 6000);
    return () => clearTimeout(timer);
  }, [ready]);
  return (
    <div className={styles.surface}>
      <div
        className={styles.content}
        data-ready={ready}
        inert={!ready}
        aria-hidden={!ready || undefined}
      >
        {children}
      </div>
      {!ready && (
        <div className={styles.loading}>
          <div role="status" className={styles.status}>
            <LogoAnimation size={20} />
            <span>{label}</span>
          </div>
          {slow && (
            <div className={styles.recovery}>
              <p>{t("Taking longer than usual. Your input is still here.")}</p>
              <Button variant="ghost" size="sm" onClick={onContinue}>
                {t("Open chat")}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
