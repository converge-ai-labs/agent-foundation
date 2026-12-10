import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CompanionBubble } from "../shell/companion";
import { pageLifecycle, pageVisible } from "../page-lifecycle";
import { TransportContext } from "../transport/context";
import { publishHostNotification } from "./host-events";
import type { AppNotification } from "./contract";
import { AppSlot, useAppRegistry, type LoadedApp } from "./registry";
import styles from "./slots.module.css";

type Incoming = Omit<
  AppNotification,
  "expiresAt" | "dismiss" | "open" | "urgent"
> & {
  timeout: number;
  open(): void;
};
type Presentation = (
  { app: LoadedApp } | { anchor: HTMLElement; setPaused(paused: boolean): void }
) & {
  notice: AppNotification;
  complete(outcome: "fallback" | "dismiss" | "open"): void;
};

// The built-in bubble owns a pausable lifetime. App presenters keep their absolute deadline.
function bubbleClock(expiresAt: number, expire: () => void) {
  let deadline = expiresAt;
  let pausedMs: number | null = null;
  const remaining = () => pausedMs ?? Math.max(0, deadline - Date.now());
  const arm = () =>
    Number.isFinite(deadline) ? setTimeout(expire, remaining()) : undefined;
  let timer = arm();
  return {
    setPaused(paused: boolean) {
      if (paused === (pausedMs !== null)) return;
      if (paused) {
        pausedMs = remaining();
        clearTimeout(timer);
        if (pausedMs === 0) expire();
      } else {
        deadline = Date.now() + remaining();
        pausedMs = null;
        timer = arm();
      }
    },
    finish() {
      clearTimeout(timer);
      return remaining();
    },
  };
}

export function useAppNotifications() {
  const registry = useAppRegistry();
  const transport = useContext(TransportContext);
  const latest = useRef(registry);
  latest.current = registry;
  const [notices, setNotices] = useState<Presentation[]>([]);
  const anchor = useRef<HTMLElement | null>(null);
  // Reserve synchronously: multiple notices may arrive in one React batch.
  const bubble = useRef<Presentation | null>(null);
  const setCompanionAnchor = useCallback((node: HTMLElement | null) => {
    if (node !== anchor.current) bubble.current?.complete("fallback");
    anchor.current = node;
  }, []);
  const present = useCallback(
    (
      input: Incoming,
      core: (remaining: number, notice: AppNotification) => void,
    ) => {
      const { apps, inventory, report } = latest.current;
      const app = apps.find(
        ({ entry }) =>
          entry.app_id === inventory?.surfaces.notification_presenter &&
          entry.surfaces?.includes("notification_presenter"),
      );
      const presenter = app?.contribution.notificationPresenter;
      const urgent =
        input.status === "needs_human" || input.status === "suspended";
      const expiresAt = input.timeout
        ? Date.now() + input.timeout
        : Number.POSITIVE_INFINITY;
      const { timeout: _timeout, open: _open, ...content } = input;
      const observed = Object.freeze({ ...content, urgent, expiresAt });
      let owner: "presenter" | "core" | "finished" = "presenter";
      const complete = (outcome: "dismiss" | "open") => {
        if (owner === "finished") return;
        owner = "finished";
        setNotices((previous) =>
          previous.filter(({ notice }) => notice.id !== input.id),
        );
        if (transport)
          publishHostNotification(transport, {
            type: outcome === "open" ? "opened" : "dismissed",
            notice: observed,
          });
        if (outcome === "open") input.open();
      };
      let clock: ReturnType<typeof bubbleClock> | undefined;
      const presenterAction: Presentation["complete"] = (outcome) => {
        if (owner !== "presenter") return;
        if (bubble.current?.notice === notice) bubble.current = null;
        const remaining = clock?.finish() ?? expiresAt - Date.now();
        if (outcome === "fallback" && remaining > 0) {
          owner = "core";
          setNotices((previous) =>
            previous.filter(({ notice }) => notice.id !== input.id),
          );
          core(Number.isFinite(remaining) ? remaining : 0, {
            ...observed,
            dismiss: () => complete("dismiss"),
            // Once handed off, the core toast owns its hover/focus-paused timer.
            open: () => complete("open"),
          });
          return;
        }
        complete(outcome === "open" && remaining > 0 ? "open" : "dismiss");
      };
      const notice: AppNotification = {
        ...observed,
        dismiss: () => presenterAction("dismiss"),
        open: () => presenterAction("open"),
      };
      if (transport)
        publishHostNotification(transport, {
          type: "arrived",
          notice: observed,
        });
      if (
        inventory?.surfaces.notification_presenter === "core" &&
        !urgent &&
        anchor.current &&
        pageVisible() &&
        !bubble.current
      ) {
        clock = bubbleClock(expiresAt, notice.dismiss);
        const item = {
          anchor: anchor.current,
          setPaused(paused: boolean) {
            if (owner === "presenter") clock?.setPaused(paused);
          },
          notice,
          complete: presenterAction,
        };
        bubble.current = item;
        setNotices((previous) => [...previous, item]);
        return;
      }
      if (
        !app ||
        !presenter ||
        (urgent && inventory?.surfaces.notification_urgent !== "presenter") ||
        document.visibilityState === "hidden"
      )
        return presenterAction("fallback");
      try {
        if (presenter.accepts?.(notice) === false)
          return presenterAction("fallback");
      } catch {
        report(app.entry.app_id, "notification-presenter");
        return presenterAction("fallback");
      }
      if (owner === "presenter")
        setNotices((previous) => [
          ...previous,
          { app, notice, complete: presenterAction },
        ]);
    },
    [transport],
  );
  const activeId = registry.inventory?.surfaces.notification_presenter;
  const fallback = notices.filter((item) =>
    "app" in item
      ? item.app.entry.app_id !== activeId ||
        !registry.apps.includes(item.app) ||
        (item.notice.urgent &&
          registry.inventory?.surfaces.notification_urgent !== "presenter")
      : activeId !== "core",
  );
  useEffect(() => {
    fallback.forEach(({ complete }) => complete("fallback"));
  }, [fallback]);
  return {
    present,
    setCompanionAnchor,
    presentation: notices.length ? (
      <div className={styles.presenter} aria-live="polite">
        {notices.map((item) => (
          <PresentedNotice key={item.notice.id} item={item} />
        ))}
      </div>
    ) : undefined,
  };
}

function PresentedNotice({ item }: { item: Presentation }) {
  const { notice, complete } = item;
  const [frame, setFrame] = useState<HTMLElement | null>(
    "anchor" in item ? item.anchor : null,
  );
  const lease = useRef(0);
  useEffect(() => {
    if (!frame) return;
    const current = ++lease.current;
    const fallback = () => complete("fallback");
    const stop = pageLifecycle.subscribe((state) => {
      if (state.phase !== "visible") fallback();
    });
    if (document.visibilityState === "hidden") fallback();
    const timer =
      "app" in item && Number.isFinite(notice.expiresAt)
        ? setTimeout(
            () => complete("dismiss"),
            Math.max(0, notice.expiresAt - Date.now()),
          )
        : undefined;
    return () => {
      stop();
      clearTimeout(timer);
      queueMicrotask(() => {
        if (lease.current === current) fallback();
      });
    };
  }, [complete, frame, item, notice.expiresAt]);
  if ("anchor" in item)
    return createPortal(
      <CompanionBubble notice={notice} onPauseChange={item.setPaused} />,
      item.anchor,
    );
  const { app } = item;
  const Presenter = app.contribution.notificationPresenter!.component;
  return (
    <div ref={setFrame}>
      {frame && (
        <AppSlot
          app={app}
          slot="notification-presenter"
          onFailure={() => complete("fallback")}
        >
          <Presenter
            notice={notice}
            decline={() => complete("fallback")}
            portalTarget={frame}
          />
        </AppSlot>
      )}
    </div>
  );
}
