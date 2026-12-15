import { useSyncExternalStore } from "react";

export type PageState = {
  phase: "visible" | "grace" | "quiesced";
  online: boolean;
  generation: number;
};

export const overlayDisplay = "(display-mode: window-controls-overlay)";
const appDisplays = ["(display-mode: standalone)", overlayDisplay];

export const isStandalone = () =>
  appDisplays.some(
    (query) => globalThis.window?.matchMedia?.(query)?.matches,
  ) ||
  (globalThis.navigator as (Navigator & { standalone?: boolean }) | undefined)
    ?.standalone === true;

function subscribeStandalone(listener: () => void) {
  const displays = appDisplays.map((query) => window.matchMedia?.(query));
  for (const display of displays)
    display?.addEventListener?.("change", listener);
  return () => {
    for (const display of displays)
      display?.removeEventListener?.("change", listener);
  };
}

export function useStandalone() {
  return useSyncExternalStore(subscribeStandalone, isStandalone);
}

export const reloadDocument = () => window.location.reload();

const visible = () => globalThis.document?.visibilityState !== "hidden";
const online = () => globalThis.navigator?.onLine !== false;

// One page clock. Imperative subscribers run in the platform event itself:
// a standalone app can be frozen before React commits or a timer gets a turn.
export class PageLifecycle {
  private state: PageState = { phase: "visible", online: true, generation: 0 };
  private readonly listeners = new Set<
    (state: PageState, previous: PageState) => void
  >();
  private timer?: ReturnType<typeof setTimeout>;
  private away = false;

  getSnapshot = () => this.state;

  private update(phase: PageState["phase"], connected = this.state.online) {
    const previous = this.state;
    if (previous.phase === phase && previous.online === connected) return;
    this.state = {
      phase,
      online: connected,
      generation: previous.generation + 1,
    };
    for (const listener of this.listeners) listener(this.state, previous);
  }

  private check = () => {
    if (this.away || !visible()) {
      if (this.state.phase === "visible")
        this.update(
          this.away || isStandalone() ? "quiesced" : "grace",
          online(),
        );
      else this.update(this.state.phase, online());
      if (this.state.phase === "grace" && this.timer === undefined) {
        const timer = setTimeout(() => {
          if (this.timer !== timer) return;
          this.timer = undefined;
          this.update("quiesced");
        }, 15_000);
        this.timer = timer;
      }
    } else {
      clearTimeout(this.timer);
      this.timer = undefined;
      this.update("visible", online());
    }
  };

  private park = () => {
    this.away = true;
    clearTimeout(this.timer);
    this.timer = undefined;
    this.update("quiesced", online());
  };

  private show = () => {
    this.away = false;
    this.check();
  };

  private visibility = () => {
    if (visible()) this.away = false;
    this.check();
  };

  subscribe = (listener: (state: PageState, previous: PageState) => void) => {
    if (this.listeners.size === 0) {
      globalThis.document?.addEventListener(
        "visibilitychange",
        this.visibility,
      );
      globalThis.document?.addEventListener("freeze", this.park);
      globalThis.document?.addEventListener("resume", this.show);
      globalThis.window?.addEventListener?.("pagehide", this.park);
      globalThis.window?.addEventListener?.("pageshow", this.show);
      globalThis.window?.addEventListener?.("online", this.check);
      globalThis.window?.addEventListener?.("offline", this.check);
      this.check();
    }
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size !== 0) return;
      clearTimeout(this.timer);
      this.timer = undefined;
      this.away = false;
      globalThis.document?.removeEventListener(
        "visibilitychange",
        this.visibility,
      );
      globalThis.document?.removeEventListener("freeze", this.park);
      globalThis.document?.removeEventListener("resume", this.show);
      globalThis.window?.removeEventListener?.("pagehide", this.park);
      globalThis.window?.removeEventListener?.("pageshow", this.show);
      globalThis.window?.removeEventListener?.("online", this.check);
      globalThis.window?.removeEventListener?.("offline", this.check);
      this.update("visible", true);
    };
  };
}

export const pageLifecycle = new PageLifecycle();
export const pageVisible = () =>
  visible() && pageLifecycle.getSnapshot().phase === "visible";
export const canConnect = () => pageVisible() && online();
export const usePageVisible = () =>
  useSyncExternalStore(pageLifecycle.subscribe, pageVisible);

export const usePageState = () =>
  useSyncExternalStore(pageLifecycle.subscribe, pageLifecycle.getSnapshot);

export function waitForConnectable(signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  if (canConnect()) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const unsubscribe = pageLifecycle.subscribe(() => {
      if (!canConnect()) return;
      unsubscribe();
      signal.removeEventListener("abort", abort);
      resolve();
    });
    const abort = () => {
      unsubscribe();
      reject(signal.reason);
    };
    signal.addEventListener("abort", abort, { once: true });
  });
}
