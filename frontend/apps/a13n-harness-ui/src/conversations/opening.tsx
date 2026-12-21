import {
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

const INITIAL_FILL_MS = 250;

/** Give an underfilled first window one earlier read before revealing it. */
export function useInitialHistoryFill(
  reader: RefObject<HTMLElement | null>,
  {
    enabled,
    skip,
    hasEarlier,
    load,
  }: {
    enabled: boolean;
    skip: boolean;
    hasEarlier: boolean;
    load: () => { done: Promise<unknown>; cancel: () => void };
  },
) {
  const [settled, setSettled] = useState(false);
  const attempted = useRef(false);
  const start = useEffectEvent(load);
  useLayoutEffect(() => {
    if (settled) return;
    if (skip) {
      setSettled(true);
      return;
    }
    if (!enabled || !reader.current) return;
    const element = reader.current;
    let active = true;
    let cancel: (() => void) | undefined;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    let observer: ResizeObserver | undefined;
    const finish = () => {
      if (!active) return;
      if (timeout !== undefined) clearTimeout(timeout);
      cancel = undefined;
      setSettled(true);
    };
    const measure = () => {
      if (!active) return;
      if (
        !hasEarlier ||
        attempted.current ||
        (element.clientHeight > 0 &&
          element.scrollHeight > element.clientHeight + 1)
      ) {
        finish();
        return;
      }
      if (!element.clientHeight) {
        if (typeof ResizeObserver === "undefined") finish();
        else if (!observer) {
          observer = new ResizeObserver(measure);
          observer.observe(element);
        }
        return;
      }
      observer?.disconnect();
      attempted.current = true;
      const request = start();
      cancel = request.cancel;
      timeout = setTimeout(() => {
        cancel?.();
        finish();
      }, INITIAL_FILL_MS);
      void request.done.then(finish, finish);
    };
    measure();
    return () => {
      active = false;
      observer?.disconnect();
      if (timeout !== undefined) clearTimeout(timeout);
      cancel?.();
    };
  }, [enabled, hasEarlier, reader, settled, skip]);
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
