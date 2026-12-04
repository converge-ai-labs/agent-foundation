import { useCallback, useEffect, useRef, useState } from "react";
import { pageLifecycle } from "../page-lifecycle";
import type { AppNotification } from "./contract";
import { AppSlot, useAppRegistry, type LoadedApp } from "./registry";
import styles from "./slots.module.css";

type Incoming = Omit<AppNotification, "expiresAt" | "dismiss" | "open"> & {
  timeout: number;
  open(): void;
};
type Presentation = {
  app: LoadedApp;
  notice: AppNotification;
  complete(outcome: "fallback" | "dismiss" | "open"): void;
};

export function useAppNotifications() {
  const registry = useAppRegistry();
  const latest = useRef(registry);
  latest.current = registry;
  const [notices, setNotices] = useState<Presentation[]>([]);
  const present = useCallback(
    (input: Incoming, core: (remaining: number) => void) => {
      const { apps, inventory, report } = latest.current;
      const app = apps.find(
        ({ entry }) =>
          entry.app_id === inventory?.surfaces.notification_presenter &&
          entry.surfaces?.includes("notification_presenter"),
      );
      const presenter = app?.contribution.notificationPresenter;
      const urgent =
        input.status === "needs_human" || input.status === "suspended";
      if (
        !app ||
        !presenter ||
        (urgent && inventory?.surfaces.notification_urgent !== "presenter") ||
        document.visibilityState === "hidden"
      )
        return core(input.timeout);
      const expiresAt = input.timeout
        ? Date.now() + input.timeout
        : Number.POSITIVE_INFINITY;
      let finished = false;
      const complete: Presentation["complete"] = (outcome) => {
        if (finished) return;
        finished = true;
        setNotices((previous) =>
          previous.filter(({ notice }) => notice.id !== input.id),
        );
        const remaining = expiresAt - Date.now();
        if (remaining <= 0) return;
        if (outcome === "fallback")
          core(Number.isFinite(remaining) ? remaining : 0);
        if (outcome === "open") input.open();
      };
      const notice: AppNotification = {
        id: input.id,
        kind: input.kind,
        status: input.status,
        title: input.title,
        message: input.message,
        expiresAt,
        dismiss: () => complete("dismiss"),
        open: () => complete("open"),
      };
      try {
        if (presenter.accepts?.(notice) === false) return complete("fallback");
      } catch {
        report(app.entry.app_id, "notification-presenter");
        return complete("fallback");
      }
      if (!finished)
        setNotices((previous) => [...previous, { app, notice, complete }]);
    },
    [],
  );
  const activeId = registry.inventory?.surfaces.notification_presenter;
  const fallback = notices.filter(
    ({ app, notice }) =>
      app.entry.app_id !== activeId ||
      !registry.apps.includes(app) ||
      ((notice.status === "needs_human" || notice.status === "suspended") &&
        registry.inventory?.surfaces.notification_urgent !== "presenter"),
  );
  useEffect(() => {
    fallback.forEach(({ complete }) => complete("fallback"));
  }, [fallback]);
  return {
    present,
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
  const { app, notice, complete } = item;
  const Presenter = app.contribution.notificationPresenter!.component;
  const [frame, setFrame] = useState<HTMLDivElement | null>(null);
  const lease = useRef(0);
  useEffect(() => {
    if (!frame) return;
    const current = ++lease.current;
    const fallback = () => complete("fallback");
    const stop = pageLifecycle.subscribe((state) => {
      if (state.phase !== "visible") fallback();
    });
    if (document.visibilityState === "hidden") fallback();
    const timer = Number.isFinite(notice.expiresAt)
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
  }, [complete, frame, notice.expiresAt]);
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
