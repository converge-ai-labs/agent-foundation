import { useTranslation } from "../i18n";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Button, Tooltip, TooltipPopup, TooltipTrigger } from "a13n-ui";
import { Check, Copy } from "@phosphor-icons/react";
import styles from "./conversation.module.css";
import { copyText } from "../platform";

function MessageTime({ timestamp }: { timestamp: string | number }) {
  const { i18n } = useTranslation();
  const date = new Date(timestamp);
  if (!Number.isFinite(date.getTime())) return null;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const weekStart = new Date(today);
  weekStart.setDate(today.getDate() - 6);
  const day: Intl.DateTimeFormatOptions =
    date >= today
      ? {}
      : date >= weekStart
        ? { weekday: "long" }
        : {
            month: "short",
            day: "numeric",
            ...(date.getFullYear() !== today.getFullYear() && {
              year: "numeric",
            }),
          };
  const time: Intl.DateTimeFormatOptions = {
    hour: "numeric",
    minute: "2-digit",
  };
  const label = day.weekday
    ? `${date.toLocaleDateString(i18n.language, day)} ${date.toLocaleTimeString(i18n.language, time)}`
    : date.toLocaleString(i18n.language, { ...day, ...time });
  return (
    <time
      className={styles.messageTime}
      dateTime={date.toISOString()}
      title={date.toLocaleString(i18n.language)}
    >
      {label}
    </time>
  );
}

class CopyTextUnavailable extends Error {}

// A delayed load should not overwrite a later Copy from another message.
let pendingLoad: AbortController | undefined;

export function CopyMessage({
  text,
  loadText,
  unavailableMessage,
  timestamp,
  truncated = false,
  action,
}: {
  text?: string;
  loadText?: (signal: AbortSignal) => Promise<string | null>;
  unavailableMessage?: string;
  timestamp?: string | number;
  truncated?: boolean;
  action?: ReactNode;
}) {
  const { t } = useTranslation();
  const [state, setState] = useState<
    "idle" | "copying" | "copied" | "unavailable" | "error"
  >("idle");
  const copy = useRef<AbortController | null>(null);
  useEffect(() => () => copy.current?.abort(), []);
  useEffect(() => {
    if (state !== "copied") return;
    const timer = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(timer);
  }, [state]);
  const label =
    state === "copied"
      ? t("Copied")
      : truncated
        ? t("Copy available preview")
        : t("Copy message");
  return (
    <div className={styles.messageActions}>
      {(loadText || text?.trim()) && (
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                variant="ghost"
                size="icon-sm"
                disabled={state === "copying"}
              />
            }
            className={styles.copyMessage}
            aria-label={label}
            aria-busy={state === "copying" || undefined}
            onClick={async () => {
              pendingLoad?.abort();
              setState("copying");
              const controller = loadText ? new AbortController() : undefined;
              try {
                if (loadText && controller) {
                  pendingLoad = copy.current = controller;
                  const value = loadText(controller.signal)
                    .catch(() => null)
                    .then((loaded) => {
                      controller.signal.throwIfAborted();
                      if (loaded === null) throw new CopyTextUnavailable();
                      return loaded;
                    });
                  await copyText(value);
                } else {
                  await copyText(text ?? "");
                }
                setState("copied");
              } catch (error) {
                setState(
                  controller?.signal.aborted
                    ? "idle"
                    : error instanceof CopyTextUnavailable
                      ? "unavailable"
                      : "error",
                );
              } finally {
                if (pendingLoad === controller) pendingLoad = undefined;
                if (copy.current === controller) copy.current = null;
              }
            }}
          >
            {state === "copied" ? (
              <Check aria-hidden="true" />
            ) : (
              <Copy aria-hidden="true" />
            )}
          </TooltipTrigger>
          <TooltipPopup>{label}</TooltipPopup>
        </Tooltip>
      )}
      {action}
      {timestamp != null && <MessageTime timestamp={timestamp} />}
      <span className="sr-only" aria-live="polite">
        {state === "copied" ? t("Copied to clipboard") : ""}
      </span>
      {(state === "error" || state === "unavailable") && (
        <small className={styles.copyError} role="alert">
          {(state === "unavailable" && unavailableMessage) ||
            t("Could not copy. Try again or select the text to copy manually.")}
        </small>
      )}
    </div>
  );
}
