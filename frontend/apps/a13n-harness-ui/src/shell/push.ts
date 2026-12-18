import {
  ApiError,
  result,
  type Schema,
  type Transport,
} from "../transport/client";
import { notificationBrowserId } from "./notification-browser";
import { readLanguage } from "../i18n/preferences";
import {
  preferenceStorageKey,
  readPreference,
  writePreference,
} from "./preferences";

export class PushError extends Error {
  constructor(
    message: string,
    readonly registration?: {
      guidance: string;
      detail: string;
      cause: unknown;
    },
  ) {
    super(
      registration
        ? `${message} ${registration.guidance} Browser detail: ${registration.detail}`
        : message,
      registration ? { cause: registration.cause } : undefined,
    );
  }
}

export type NotificationAudience = "workspace" | "mine";
export const notificationAudience = (): NotificationAudience =>
  readPreference("notifications.audience", "workspace") === "mine"
    ? "mine"
    : "workspace";

export type NotificationScope = "all" | "bot" | "inbox";
export const notificationScope = (): NotificationScope => {
  const scope = readPreference("notifications.scope", "all");
  return scope === "bot" || scope === "inbox" ? scope : "all";
};
const SUBSCRIPTION = "notifications.push-subscription";
const FINGERPRINT = "notifications.push-fingerprint";
const ACTIVITY = "notifications.push-activity";
let fingerprintReliable = true;

function clearFingerprint() {
  if (writePreference(FINGERPRINT, "")) return;
  try {
    // Removing a key can still work when a write exceeds storage quota.
    localStorage.removeItem(preferenceStorageKey(FINGERPRINT));
  } catch {
    fingerprintReliable = false;
  }
}
const storageKeys = new Set(
  [
    SUBSCRIPTION,
    "notifications.enabled",
    "notifications.audience",
    "notifications.scope",
    "language",
  ].map(preferenceStorageKey),
);
export const isPushStorageEvent = (event: StorageEvent) =>
  event.key === null || storageKeys.has(event.key);
export const pushActivityInterval = 12 * 60_000;

async function fingerprint(body: Schema<"PushSubscriptionInput">) {
  // Fixed field order; hash rather than duplicate the endpoint or its credentials in localStorage.
  const value = new TextEncoder().encode(JSON.stringify(body));
  const digest = await crypto.subtle.digest("SHA-256", value);
  return Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

const synchronizing = new WeakMap<
  Transport,
  { preferences: string; task: Promise<void> }
>();
export const pushSubscriptionId = () => readPreference(SUBSCRIPTION, "");
export const supportsPush = () =>
  window.isSecureContext &&
  typeof Notification !== "undefined" &&
  "serviceWorker" in navigator &&
  "PushManager" in window;

let localTail: Promise<unknown> = Promise.resolve();

async function serialized<T>(operation: () => Promise<T>): Promise<T> {
  if (navigator.locks)
    return navigator.locks.request("a13n-harness-ui.push", operation);
  const next = localTail.then(operation);
  localTail = next.catch(() => {});
  return next;
}

function keyBytes(key: string): Uint8Array<ArrayBuffer> {
  const value = atob(
    key.replace(/-/g, "+").replace(/_/g, "/") +
      "=".repeat((4 - (key.length % 4)) % 4),
  );
  return Uint8Array.from(value, (character) => character.charCodeAt(0));
}

export async function notificationWorker(): Promise<ServiceWorkerRegistration> {
  await navigator.serviceWorker.register("/sw.js", {
    scope: "/",
    updateViaCache: "none",
  });
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      navigator.serviceWorker.ready,
      new Promise<never>((_, reject) => {
        timeout = setTimeout(
          () =>
            reject(
              new PushError(
                "Background notification setup timed out. Try again.",
              ),
            ),
          15000,
        );
      }),
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

export function enablePush(transport: Transport, prompt = true): Promise<void> {
  if (prompt) return syncSubscription(transport, true);
  const preferences = JSON.stringify([
    pushSubscriptionId(),
    notificationScope(),
    notificationAudience(),
    readLanguage(),
  ]);
  const active = synchronizing.get(transport);
  if (active?.preferences === preferences) return active.task;
  const task = syncSubscription(transport, false).finally(() => {
    if (synchronizing.get(transport)?.task === task)
      synchronizing.delete(transport);
  });
  synchronizing.set(transport, { preferences, task });
  return task;
}

async function syncSubscription(
  transport: Transport,
  prompt: boolean,
): Promise<void> {
  if (!supportsPush())
    throw new PushError(
      "Use a supported browser with HTTPS for background alerts. On iPhone or iPad, add Harness to your Home Screen first.",
    );
  // Request directly from the user's gesture, before network or worker awaits.
  const permission =
    prompt && Notification.permission === "default"
      ? await Notification.requestPermission()
      : Notification.permission;
  if (permission !== "granted")
    throw new PushError(
      "Allow notifications in this site's browser settings first.",
    );
  const browserId = await notificationBrowserId();
  await serialized(async () => {
    if (readPreference("notifications.enabled", "true") === "false") return;
    // A queued refresh must not undo a concurrent explicit disable.
    if (!prompt && !pushSubscriptionId()) return;
    const previousId = pushSubscriptionId();
    const configuration = await result(
      transport.client.GET("/api/push/configuration", {
        signal: AbortSignal.timeout(15000),
      }),
    );
    const registration = await notificationWorker();
    const publicKey = keyBytes(configuration.public_key);
    let subscription = await registration.pushManager.getSubscription();
    const existingKey = subscription?.options.applicationServerKey;
    const keyChanged =
      !!existingKey &&
      String(new Uint8Array(existingKey)) !== String(publicKey);
    if (!prompt && (!subscription || keyChanged))
      throw new PushError(
        "This device's push subscription has expired. Reconnect background notifications.",
      );
    // An explicit reconnect must replace endpoints rejected by the provider,
    // even when getSubscription() still returns the old browser object.
    if (subscription && (keyChanged || (prompt && previousId))) {
      await subscription.unsubscribe();
      subscription = null;
    }
    const untracked = !subscription || !previousId;
    if (!subscription) {
      try {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: publicKey,
        });
      } catch (error) {
        const detail =
          error instanceof Error
            ? `${error.name}: ${error.message}`
            : String(error);
        const guidance = /push service|AbortError/i.test(detail)
          ? "Check your network and notification service. On Android, also check Google Play services, your VPN and firewall."
          : "Check this site's notification permission and browser push support.";
        throw new PushError(
          "Browser push registration failed before a subscription could be saved to Harness UI.",
          { guidance, detail, cause: error },
        );
      }
    }
    try {
      const data = subscription.toJSON();
      if (!data.keys?.p256dh || !data.keys.auth)
        throw new PushError(
          "This browser did not return a complete push subscription.",
        );
      // The user may turn reminders off while the permission prompt or worker is pending.
      if (readPreference("notifications.enabled", "true") === "false") {
        await subscription.unsubscribe();
        return;
      }
      const body = {
        endpoint: subscription.endpoint,
        keys: { p256dh: data.keys.p256dh, auth: data.keys.auth },
        origin: window.location.origin,
        scope: notificationScope(),
        only_browser_id: notificationAudience() === "mine" ? browserId : null,
        language: readLanguage(),
      };
      const digest = await fingerprint(body);
      if (
        !prompt &&
        previousId &&
        fingerprintReliable &&
        readPreference(FINGERPRINT, "") === `${previousId}:${digest}`
      )
        return;
      // The server may commit even when the request does not acknowledge it.
      clearFingerprint();
      const saved = await result(
        transport.client.PUT("/api/push/subscription", {
          signal: AbortSignal.timeout(15000),
          body,
        }),
      );
      writePreference(SUBSCRIPTION, saved.subscription_id);
      // Storage is required to reconcile/disable the same subscription after reload.
      if (pushSubscriptionId() !== saved.subscription_id) {
        await subscription.unsubscribe();
        await transport.client.DELETE(
          "/api/push/subscriptions/{subscription_id}",
          {
            signal: AbortSignal.timeout(15000),
            params: { path: { subscription_id: saved.subscription_id } },
          },
        );
        throw new PushError(
          "Browser storage is unavailable; background notifications were not enabled.",
        );
      }
      fingerprintReliable = writePreference(
        FINGERPRINT,
        `${saved.subscription_id}:${digest}`,
      );
      if (prompt || saved.subscription_id !== previousId)
        writePreference(ACTIVITY, "");
    } catch (error) {
      // A lost PUT response may still have saved the endpoint. Invalidate new
      // subscriptions so an unsuccessful opt-in cannot leave invisible delivery.
      // Keep an already tracked subscription on a transient refresh failure.
      if (untracked) await subscription.unsubscribe();
      throw error;
    }
  });
}

export async function disablePush(transport?: Transport): Promise<void> {
  await serialized(async () => {
    const id = pushSubscriptionId();
    // Invalidate the browser subscription even if the server is unreachable.
    let browserRemoved = false;
    try {
      if (supportsPush()) {
        const registration = await navigator.serviceWorker.getRegistration("/");
        const subscription = await registration?.pushManager.getSubscription();
        browserRemoved = !subscription || (await subscription.unsubscribe());
        for (const notice of (await registration?.getNotifications()) ?? [])
          notice.close();
      }
    } catch {
      // Still attempt server removal when the browser API fails.
    }
    let serverRemoved = false;
    try {
      if (id && transport) {
        await transport.client.DELETE(
          "/api/push/subscriptions/{subscription_id}",
          {
            signal: AbortSignal.timeout(15000),
            params: { path: { subscription_id: id } },
          },
        );
        serverRemoved = true;
      }
    } catch {
      // Invalidating either side prevents further delivery to this subscription.
    }
    if (browserRemoved || serverRemoved || !id) {
      writePreference(SUBSCRIPTION, "");
      clearFingerprint();
      writePreference(ACTIVITY, "");
    } else
      throw new PushError(
        "Could not disable background notifications. Check browser site permissions and try again.",
      );
  });
}

export async function reportPushActivity(
  transport: Transport,
  signal: AbortSignal,
): Promise<number | undefined> {
  const pulse = () =>
    serialized(async () => {
      const id = pushSubscriptionId();
      if (
        signal.aborted ||
        !id ||
        !supportsPush() ||
        readPreference("notifications.enabled", "true") === "false" ||
        Notification.permission !== "granted" ||
        document.visibilityState !== "visible"
      )
        return undefined;
      const [previousId, previousTime] = readPreference(ACTIVITY, "").split(
        ":",
      );
      const startedAt = Date.now();
      const age = startedAt - Number(previousTime);
      if (previousId === id && age >= 0 && age < pushActivityInterval)
        return Number(previousTime) + pushActivityInterval;
      try {
        await transport.client.POST(
          "/api/push/subscriptions/{subscription_id}/activity",
          {
            signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
            params: { path: { subscription_id: id } },
          },
        );
        writePreference(ACTIVITY, `${id}:${startedAt}`);
        return startedAt + pushActivityInterval;
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 404) throw error;
        clearFingerprint();
        return "missing" as const;
      }
    });
  const next = await pulse();
  if (next !== "missing") return next;
  if (!signal.aborted) {
    // Restore a missing server row only for a still-tracked browser opt-in.
    await enablePush(transport, false);
    const restored = await pulse();
    if (restored !== "missing") return restored;
  }
}

export async function testPush(transport: Transport): Promise<void> {
  const response = await result(
    transport.client.POST("/api/push/subscriptions/{subscription_id}/test", {
      signal: AbortSignal.timeout(30000),
      params: { path: { subscription_id: pushSubscriptionId() } },
    }),
  );
  if (!response.accepted)
    throw new PushError(
      "The push service did not accept the test. Try enabling background notifications again.",
    );
}
