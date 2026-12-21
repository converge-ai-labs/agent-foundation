import type { Schema } from "../transport/client";

type BrowserChannel = Schema<"BrowserChannel">;

export const browserChannels = {
  chrome: "Google Chrome",
  "chrome-beta": "Chrome Beta",
  "chrome-dev": "Chrome Dev",
  "chrome-canary": "Chrome Canary",
  chromium: "Chromium",
  edge: "Microsoft Edge",
  brave: "Brave",
} satisfies Record<BrowserChannel, string>;

export function isBrowserChannel(value: unknown): value is BrowserChannel {
  return typeof value === "string" && Object.hasOwn(browserChannels, value);
}

type BrowserPreference = { browser: boolean; channel: BrowserChannel };
const key = "a13n-harness-ui.connect-device.browser";

export function readDeviceBrowserPreference(): BrowserPreference {
  try {
    const preference: Partial<BrowserPreference> | null = JSON.parse(
      window.localStorage.getItem(key) ?? "null",
    );
    if (
      typeof preference?.browser === "boolean" &&
      isBrowserChannel(preference.channel)
    ) {
      return { browser: preference.browser, channel: preference.channel };
    }
  } catch {
    // The wizard can still generate a command without browser storage.
  }
  return { browser: false, channel: "chrome" };
}

export function saveDeviceBrowserPreference(preference: BrowserPreference) {
  try {
    window.localStorage.setItem(key, JSON.stringify(preference));
  } catch {
    // The selection still applies to the open wizard.
  }
}
