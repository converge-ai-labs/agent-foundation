import { useSyncExternalStore } from "react";
import { isStandalone } from "../page-lifecycle";
import {
  preferenceStorageKey,
  readPreference,
  writePreference,
} from "./preferences";

const preference = "confirm-close-app-window";
const key = preferenceStorageKey(preference);
const listeners = new Set<() => void>();
let unsaved: boolean | undefined;

export function getConfirmCloseInAppWindow() {
  return unsaved ?? readPreference(preference, "on") !== "off";
}

export function setConfirmCloseInAppWindow(enabled: boolean) {
  unsaved = writePreference(preference, enabled ? "on" : "off")
    ? undefined
    : enabled;
  listeners.forEach((listener) => listener());
}

function onStorage(event: StorageEvent) {
  if (
    event.storageArea !== localStorage ||
    (event.key !== key && event.key !== null)
  )
    return;
  unsaved = undefined;
  listeners.forEach((listener) => listener());
}

export function subscribeConfirmCloseInAppWindow(listener: () => void) {
  if (listeners.size === 0) window.addEventListener("storage", onStorage);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) window.removeEventListener("storage", onStorage);
  };
}

export function useConfirmCloseInAppWindow() {
  return useSyncExternalStore(
    subscribeConfirmCloseInAppWindow,
    getConfirmCloseInAppWindow,
  );
}

function subscribeStandalone(listener: () => void) {
  const display = window.matchMedia?.("(display-mode: standalone)");
  display?.addEventListener?.("change", listener);
  return () => display?.removeEventListener?.("change", listener);
}

export function useStandalone() {
  return useSyncExternalStore(subscribeStandalone, isStandalone);
}
