/**
 * Platform adapter.
 *
 * The WebUI runs in a browser served by the Harness UI listener today. A
 * future desktop shell (for example Electron) can load the same bundle from a
 * custom protocol and inject `window.a13nDesktop` from its preload script.
 * Every host-dependent capability goes through this module so feature code
 * never assumes a same-origin browser tab.
 */

export type TitlebarLayout = "integrated" | "standalone";

export interface DesktopBridge {
  /** Absolute origin of the Harness UI listener, such as `http://127.0.0.1:8765`. */
  apiOrigin?: string;
  /** Operating system reported by the desktop shell. */
  platform?: "darwin" | "win32" | "linux";
  /** Opt into a custom titlebar. Dimensions are CSS pixels from the window edges. */
  titlebar?: {
    layout?: TitlebarLayout;
    height?: number;
    insetLeft?: number;
    insetRight?: number;
  };
  openExternal?: (url: string) => void | Promise<void>;
  copyText?: (text: string) => void | Promise<void>;
  readText?: () => string | Promise<string>;
}

declare global {
  interface Window {
    a13nDesktop?: DesktopBridge;
  }
}

function bridge(): DesktopBridge | undefined {
  return typeof window === "undefined" ? undefined : window.a13nDesktop;
}

/** Whether the bundle runs inside a desktop shell rather than a browser tab. */
export function isDesktop(): boolean {
  return bridge() !== undefined;
}

/** Desktop operating system when running inside a desktop shell. */
export function desktopPlatform(): DesktopBridge["platform"] {
  return bridge()?.platform;
}

export function hasDesktopTitlebar(): boolean {
  return bridge()?.titlebar != null;
}

function windowOverlay() {
  return (
    navigator as Navigator & {
      windowControlsOverlay?: EventTarget & { getTitlebarAreaRect(): DOMRect };
    }
  ).windowControlsOverlay;
}

export function subscribeTitlebarGeometry(listener: () => void) {
  const overlay = windowOverlay();
  overlay?.addEventListener("geometrychange", listener);
  return () => overlay?.removeEventListener("geometrychange", listener);
}

/** Native shells own their chrome even when the browser reports an overlay. */
export function titlebarLayout(overlay: boolean) {
  const host = bridge();
  if (host) {
    const bar = host.titlebar;
    if (!bar) return undefined;
    return (
      bar.layout ??
      (host.platform === "win32" || (bar.insetRight ?? 0) > 0
        ? "standalone"
        : "integrated")
    );
  }
  if (!overlay) return undefined;
  // Leave room for navigation, a short title and workspace actions in one row.
  const width = windowOverlay()?.getTitlebarAreaRect().width ?? 0;
  return navigator.platform.startsWith("Mac") && width >= 240
    ? "integrated"
    : "standalone";
}

/** Apply host geometry before the first render, leaving omitted values to CSS. */
export function applyDesktopChrome(root: HTMLElement): void {
  const host = bridge();
  if (!host) return;
  root.dataset.desktop = host.platform ?? "";
  if (!host.titlebar) return;
  root.dataset.titlebar = "";
  const { height, insetLeft, insetRight } = host.titlebar;
  for (const [name, value] of [
    ["height", height],
    ["inset-left", insetLeft],
    ["inset-right", insetRight],
  ] as const) {
    if (value !== undefined && Number.isFinite(value) && value >= 0) {
      root.style.setProperty(`--desktop-titlebar-${name}`, `${value}px`);
    }
  }
}

/**
 * Origin used for API and WebSocket requests. Browsers use the page origin;
 * a desktop shell or a build-time override can point at a separate listener.
 */
export function apiOrigin(): string {
  const configured =
    bridge()?.apiOrigin ??
    (import.meta as { env?: Record<string, string | undefined> }).env
      ?.VITE_A13N_API_ORIGIN;
  if (configured) return new URL(configured).origin;
  return window.location.origin;
}

/** Resolve an API path against the configured listener origin. */
export function apiUrl(path: string): URL {
  return new URL(path, apiOrigin());
}

/** Open a URL outside the application window. */
export function openExternal(url: string): void {
  const desktop = bridge();
  if (desktop?.openExternal) {
    void desktop.openExternal(url);
    return;
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

/** Copy text to the system clipboard. */
export async function copyText(text: string | Promise<string>): Promise<void> {
  const desktop = bridge();
  if (desktop?.copyText) return desktop.copyText(await text);
  const clipboard = navigator.clipboard;
  if (typeof text === "string") return clipboard.writeText(text);
  if (clipboard?.write && typeof ClipboardItem !== "undefined") {
    // Reserve the clipboard during the gesture while retained text loads.
    const data = text.then(
      (value) => new Blob([value], { type: "text/plain" }),
    );
    void data.catch(() => {});
    await Promise.all([
      text,
      clipboard.write([new ClipboardItem({ "text/plain": data })]),
    ]);
  } else {
    const value = await text;
    await clipboard.writeText(value);
  }
}

/** Read text from the system clipboard. */
export async function readText(): Promise<string> {
  const desktop = bridge();
  if (desktop?.readText) return desktop.readText();
  return navigator.clipboard.readText();
}

/** Whether the primary shortcut modifier is Command rather than Control. */
export function usesCommandKey(): boolean {
  const desktop = desktopPlatform();
  if (desktop) return desktop === "darwin";
  return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
}

/** Display label for the primary shortcut modifier. */
export function modifierLabel(): string {
  return usesCommandKey() ? "⌘" : "Ctrl";
}
