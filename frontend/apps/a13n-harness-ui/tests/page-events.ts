import { vi } from "vitest";

export function mockPage(standalone = false, initiallyOnline = true) {
  let visibility = "visible";
  let online = initiallyOnline;
  const doc = new EventTarget();
  const win = new EventTarget();
  vi.stubGlobal("document", doc);
  Object.defineProperty(doc, "visibilityState", { get: () => visibility });
  vi.stubGlobal(
    "window",
    Object.assign(win, {
      location: { origin: "https://example.test" },
      matchMedia: () => ({ matches: standalone }),
    }),
  );
  vi.stubGlobal("navigator", {
    get onLine() {
      return online;
    },
  });
  return {
    hide() {
      visibility = "hidden";
      doc.dispatchEvent(new Event("visibilitychange"));
    },
    show() {
      visibility = "visible";
      doc.dispatchEvent(new Event("visibilitychange"));
    },
    pagehide() {
      win.dispatchEvent(new Event("pagehide"));
    },
    pageshow() {
      win.dispatchEvent(new Event("pageshow"));
    },
    freeze() {
      doc.dispatchEvent(new Event("freeze"));
    },
    resume() {
      doc.dispatchEvent(new Event("resume"));
    },
    network(value: boolean) {
      online = value;
      win.dispatchEvent(new Event(value ? "online" : "offline"));
    },
  };
}
