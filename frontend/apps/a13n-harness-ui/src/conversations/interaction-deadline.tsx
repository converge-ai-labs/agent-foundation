import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import styles from "./conversation.module.css";

type Deadline = {
  expires_at?: string | null;
  server_time?: string | null;
  can_extend?: boolean;
};
type Reading = {
  id: string;
  expires: number;
  end: number;
  seen: number;
  interval: number;
  canExtend: boolean;
};

export function useInteractionDeadline(
  id: string,
  { expires_at, server_time, can_extend }: Deadline,
  extend: () => Promise<Deadline>,
  reconcile: () => void,
  enabled: boolean,
) {
  const [reading, setReading] = useState<Reading>();
  const [tick, setTick] = useState(() => performance.now());
  const attempt = useRef({ id, pending: false, last: -Infinity });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<Error>();
  const observe = useCallback(
    (view: Deadline, authoritative = false) => {
      if (!view.expires_at) return;
      const expires = Date.parse(view.expires_at);
      const seen = performance.now();
      const remaining =
        expires -
        (view.server_time ? Date.parse(view.server_time) : Date.now());
      if (!Number.isFinite(remaining)) return;
      const end = seen + remaining;
      setReading((previous) => {
        const prior = previous?.id === id ? previous : undefined;
        if (!prior && !authoritative) return previous;
        if (prior && expires < prior.expires) return prior;
        if (prior && expires === prior.expires)
          return {
            ...prior,
            end: Math.min(prior.end, end),
            canExtend: prior.canExtend && Boolean(view.can_extend),
          };
        return {
          id,
          expires,
          seen,
          end,
          // Treat the first observed window as an upper bound for the throttle.
          // Short requests can still refresh before they expire.
          interval:
            prior?.interval ?? Math.min(30_000, Math.max(0, remaining / 2)),
          canExtend: Boolean(view.can_extend),
        };
      });
      setTick(seen);
    },
    [id],
  );
  useEffect(() => {
    // A recovered continuation can keep its identity but no longer have a timer.
    if (!expires_at) setReading(undefined);
    else observe({ expires_at, server_time, can_extend }, true);
  }, [observe, expires_at, server_time, can_extend]);
  const current = reading?.id === id ? reading : undefined;
  const expires = current?.expires;
  // Clear errors only when the observed deadline advances or is disarmed.
  useEffect(() => setError(undefined), [expires]);
  const end = current?.end;
  const remaining =
    end === undefined ? null : Math.max(0, Math.ceil((end - tick) / 1000));
  const expired = remaining === 0;
  useEffect(() => {
    if (end === undefined || expired) return;
    const timer = window.setInterval(() => setTick(performance.now()), 250);
    return () => window.clearInterval(timer);
  }, [end, expired]);
  const available = Boolean(enabled && current?.canExtend && remaining);
  async function request(manual: boolean) {
    if (!current || !available) return;
    if (attempt.current.id !== id)
      attempt.current = { id, pending: false, last: -Infinity };
    const active = attempt.current;
    const now = performance.now();
    if (
      active.pending ||
      now >= current.end ||
      (!manual && now - Math.max(active.last, current.seen) < current.interval)
    )
      return;
    active.pending = true;
    active.last = now;
    if (manual) {
      setPending(true);
      setError(undefined);
    }
    try {
      observe(await extend());
    } catch (failure) {
      if (manual && failure instanceof Error) setError(failure);
      reconcile();
    } finally {
      active.pending = false;
      if (manual) setPending(false);
    }
  }
  return {
    remaining,
    available,
    pending,
    error,
    activity: () => void request(false),
    extend: () => void request(true),
  };
}

export function DeadlineControl({
  timer,
}: {
  timer: ReturnType<typeof useInteractionDeadline>;
}) {
  const { t } = useTranslation();
  if (timer.remaining === null) return null;
  const count = timer.remaining;
  return (
    <>
      <div className={styles.deadline}>
        <p role="status" aria-live="off">
          {count === 0
            ? t("Time to respond has ended. Waiting for the result.")
            : t("{{count, number}} seconds left", { count })}
        </p>
        {timer.available && (
          <Button
            type="button"
            size="xs"
            variant="outline"
            loading={timer.pending}
            onClick={timer.extend}
          >
            {t("Extend time")}
          </Button>
        )}
      </div>
      {timer.error && <ErrorNotice error={timer.error} />}
    </>
  );
}

export function isDeadlineNavigation(target: EventTarget) {
  return (
    target instanceof Element &&
    Boolean(
      target.closest(
        'summary, [role="tab"]:not([aria-selected="true"]), [data-slot="collapsible-trigger"]',
      ),
    )
  );
}
