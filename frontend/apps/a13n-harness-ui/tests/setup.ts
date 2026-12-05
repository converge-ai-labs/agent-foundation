// jsdom has no media queries. Tests for specific input modes override this.
import React from "react";
import { configure, getConfig } from "@testing-library/react";
import { focusManager, onlineManager } from "@tanstack/react-query";
import { afterAll, vi } from "vitest";
import userEvent from "@testing-library/user-event";

// Skip React 19 dev-only per-element Error("react-stack-top-frame") owner stack
// allocation during unit tests while keeping the React dev build (and act()).
const reactInternals = (
  React as unknown as {
    __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE?: Record<
      string,
      unknown
    >;
  }
).__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE;
if (reactInternals && "recentlyCreatedOwnerStacks" in reactInternals) {
  Object.defineProperty(reactInternals, "recentlyCreatedOwnerStacks", {
    configurable: true,
    get: () => 1e4,
    set() {},
  });
}

const patchedKey = Symbol.for("a13n.harness-ui.setup.patched");
const savedDescriptorsKey = Symbol.for("a13n.harness-ui.setup.descriptors");
const savedTimersKey = Symbol.for("a13n.harness-ui.setup.timers");

type SavedDescriptor = [object, PropertyKey, PropertyDescriptor | undefined];

type SavedTimers = {
  setInterval: typeof globalThis.setInterval;
  clearInterval: typeof globalThis.clearInterval;
  setTimeout: typeof globalThis.setTimeout;
  clearTimeout: typeof globalThis.clearTimeout;
  requestAnimationFrame: typeof window.requestAnimationFrame;
  cancelAnimationFrame: typeof window.cancelAnimationFrame;
};

if (
  typeof window !== "undefined" &&
  !(window as unknown as Record<symbol, boolean>)[patchedKey]
) {
  (window as unknown as Record<symbol, boolean>)[patchedKey] = true;
  // Skip expensive prettyDOM serialization during intermediate waitFor/findBy*
  // retries while keeping full prettyDOM output when a query actually fails.
  const defaultGetElementError = getConfig().getElementError;
  configure({
    getElementError(message, container) {
      if (
        (
          getConfig() as unknown as {
            _disableExpensiveErrorDiagnostics?: boolean;
          }
        )._disableExpensiveErrorDiagnostics
      ) {
        const error = new Error(message ?? "Unable to find element");
        error.name = "TestingLibraryElementError";
        return error;
      }
      return defaultGetElementError(message, container);
    },
  });
  // @testing-library/dom's waitFor polls every 50ms when waiting on non-DOM
  // conditions (mock calls, hook state, query cache). Shortening only that
  // polling callback eliminates idle wall-clock sleeps without affecting app timers.
  const nativeSetInterval = globalThis.setInterval.bind(globalThis);
  const fastSetInterval = ((
    callback: TimerHandler,
    delay?: number,
    ...args: unknown[]
  ) => {
    const adjusted =
      delay === 50 &&
      typeof callback === "function" &&
      callback.name === "checkRealTimersCallback"
        ? 1
        : delay;
    return nativeSetInterval(callback, adjusted, ...args);
  }) as typeof globalThis.setInterval;
  Object.defineProperty(globalThis, "setInterval", {
    configurable: true,
    writable: true,
    value: fastSetInterval,
  });
  Object.defineProperty(window, "setInterval", {
    configurable: true,
    writable: true,
    value: fastSetInterval,
  });

  // jsdom implements requestAnimationFrame with a lazy persistent setInterval
  // handle; if any rAF is queued while setInterval is faked (e.g. via
  // vi.useFakeTimers({ toFake: ["setInterval", ...] })), jsdom caches the dead
  // fake timer id and stops firing rAF for the rest of the worker's lifetime.
  // Delegating to setTimeout avoids that leak and works with fake timers.
  const raf = (callback: FrameRequestCallback) =>
    window.setTimeout(
      () => callback(performance.now()),
      0,
    ) as unknown as number;
  const caf = (id: number) => {
    window.clearTimeout(id);
  };
  Object.defineProperty(window, "requestAnimationFrame", {
    configurable: true,
    writable: true,
    value: raf,
  });
  Object.defineProperty(window, "cancelAnimationFrame", {
    configurable: true,
    writable: true,
    value: caf,
  });
  Object.defineProperty(globalThis, "requestAnimationFrame", {
    configurable: true,
    writable: true,
    value: raf,
  });
  Object.defineProperty(globalThis, "cancelAnimationFrame", {
    configurable: true,
    writable: true,
    value: caf,
  });

  (window as unknown as Record<symbol, SavedTimers>)[savedTimersKey] = {
    setInterval: fastSetInterval,
    clearInterval: globalThis.clearInterval,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    requestAnimationFrame: raf,
    cancelAnimationFrame: caf,
  };

  const saved: SavedDescriptor[] = [
    [
      Element.prototype,
      "getAnimations",
      Object.getOwnPropertyDescriptor(Element.prototype, "getAnimations"),
    ],
    [
      HTMLElement.prototype,
      "scrollIntoView",
      Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView"),
    ],
    [
      HTMLElement.prototype,
      "hasPointerCapture",
      Object.getOwnPropertyDescriptor(
        HTMLElement.prototype,
        "hasPointerCapture",
      ),
    ],
    [
      HTMLElement.prototype,
      "setPointerCapture",
      Object.getOwnPropertyDescriptor(
        HTMLElement.prototype,
        "setPointerCapture",
      ),
    ],
    [
      HTMLElement.prototype,
      "releasePointerCapture",
      Object.getOwnPropertyDescriptor(
        HTMLElement.prototype,
        "releasePointerCapture",
      ),
    ],
    [
      Range.prototype,
      "getClientRects",
      Object.getOwnPropertyDescriptor(Range.prototype, "getClientRects"),
    ],
    [
      Range.prototype,
      "getBoundingClientRect",
      Object.getOwnPropertyDescriptor(Range.prototype, "getBoundingClientRect"),
    ],
    [
      globalThis,
      "performance",
      Object.getOwnPropertyDescriptor(globalThis, "performance"),
    ],
    [
      window,
      "performance",
      Object.getOwnPropertyDescriptor(window, "performance"),
    ],
    [
      window,
      "innerWidth",
      Object.getOwnPropertyDescriptor(window, "innerWidth"),
    ],
    [
      window,
      "innerHeight",
      Object.getOwnPropertyDescriptor(window, "innerHeight"),
    ],
    [
      document,
      "elementFromPoint",
      Object.getOwnPropertyDescriptor(document, "elementFromPoint"),
    ],
    [
      navigator,
      "clipboard",
      Object.getOwnPropertyDescriptor(navigator, "clipboard"),
    ],
    [
      navigator,
      "serviceWorker",
      Object.getOwnPropertyDescriptor(navigator, "serviceWorker"),
    ],
    [navigator, "locks", Object.getOwnPropertyDescriptor(navigator, "locks")],
    [
      navigator,
      "platform",
      Object.getOwnPropertyDescriptor(navigator, "platform"),
    ],
    [navigator, "onLine", Object.getOwnPropertyDescriptor(navigator, "onLine")],
    [
      document,
      "visibilityState",
      Object.getOwnPropertyDescriptor(document, "visibilityState"),
    ],
    [document, "hidden", Object.getOwnPropertyDescriptor(document, "hidden")],
  ];
  (window as unknown as Record<symbol, SavedDescriptor[]>)[
    savedDescriptorsKey
  ] = saved;
  const originalUserEventSetup = userEvent.setup.bind(userEvent);
  userEvent.setup = ((options?: Parameters<typeof userEvent.setup>[0]) =>
    originalUserEventSetup({
      pointerEventsCheck: 0,
      skipHover: true,
      ...options,
    })) as typeof userEvent.setup;
  for (const method of [
    "click",
    "dblClick",
    "tripleClick",
    "hover",
    "unhover",
    "tab",
    "keyboard",
    "type",
    "clear",
    "selectOptions",
    "deselectOptions",
    "upload",
    "pointer",
  ] as const) {
    (userEvent as unknown as Record<string, unknown>)[method] = (
      ...args: unknown[]
    ) =>
      (
        originalUserEventSetup({
          pointerEventsCheck: 0,
          skipHover: true,
        }) as unknown as Record<string, (...a: unknown[]) => unknown>
      )[method](...args);
  }

  if (!window.matchMedia) {
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      writable: true,
      value: () => ({
        matches: false,
        addEventListener() {},
        removeEventListener() {},
      }),
    });
  }

  // Skip jsdom CSSOM parsing for runtime-injected <style> tags (for example
  // CodeMirror/style-mod themes), which fail to parse modern CSS selectors and
  // burn significant CPU on every mount without affecting jsdom layout/tests.
  const nativeCreateElement = document.createElement.bind(document);
  document.createElement = ((
    tagName: string,
    options?: ElementCreationOptions,
  ) => {
    const element = nativeCreateElement(tagName, options);
    if (tagName.toLowerCase() === "style") {
      element.setAttribute("type", "text/disabled");
    }
    return element;
  }) as typeof document.createElement;

  // jsdom's getComputedStyle parses stylesheets and allocates a full CSSOM
  // declaration on every Testing Library getByRole/userEvent walk (including
  // ::before / ::after pseudo-elements for accessible name calculation).
  const hiddenTags = new Set(["HEAD", "SCRIPT", "STYLE", "TEMPLATE", "TITLE"]);
  const blockTags = new Set([
    "ADDRESS",
    "ARTICLE",
    "ASIDE",
    "BLOCKQUOTE",
    "BODY",
    "DD",
    "DETAILS",
    "DIALOG",
    "DIV",
    "DL",
    "DT",
    "FIELDSET",
    "FIGCAPTION",
    "FIGURE",
    "FOOTER",
    "FORM",
    "H1",
    "H2",
    "H3",
    "H4",
    "H5",
    "H6",
    "HEADER",
    "HGROUP",
    "HR",
    "HTML",
    "LI",
    "MAIN",
    "NAV",
    "OL",
    "P",
    "PRE",
    "SECTION",
    "SUMMARY",
    "TABLE",
    "TBODY",
    "TFOOT",
    "THEAD",
    "TR",
    "UL",
  ]);
  const makeStaticStyle = (display: string) =>
    ({
      content: "none",
      display,
      visibility: "visible",
      pointerEvents: "auto",
      paddingTop: "",
      paddingRight: "",
      paddingBottom: "",
      paddingLeft: "",
      height: "",
      overflowX: "",
      direction: "ltr",
      fontSize: "",
      getPropertyValue(name: string) {
        if (name === "content") return "none";
        if (name === "display") return display;
        if (name === "visibility") return "visible";
        if (name === "pointer-events") return "auto";
        return "";
      },
    }) as unknown as CSSStyleDeclaration;
  const emptyPseudoStyle = makeStaticStyle("none");
  const defaultInlineStyle = makeStaticStyle("inline");
  const baseStyleProto = {
    content: "none",
    visibility: "visible",
    pointerEvents: "auto",
    paddingTop: "",
    paddingRight: "",
    paddingBottom: "",
    paddingLeft: "",
    height: "",
    overflowX: "",
    direction: "ltr",
    fontSize: "",
    set padding(value: string) {
      this.paddingTop = value;
      this.paddingRight = value;
      this.paddingBottom = value;
      this.paddingLeft = value;
    },
    getPropertyValue(this: Record<string, unknown>, name: string) {
      if (name === "content") return "none";
      if (name === "display") return String(this.display ?? "inline");
      if (name === "visibility") return String(this.visibility ?? "visible");
      if (name === "pointer-events")
        return String(this.pointerEvents ?? "auto");
      return "";
    },
  };
  window.getComputedStyle = ((el: Element, pseudo?: string | null) => {
    if (pseudo) return emptyPseudoStyle;
    const tag = el.tagName;
    const hasStyle = el.hasAttribute("style");
    const inline = hasStyle ? (el as HTMLElement).style : undefined;
    const hidden =
      (el as HTMLElement).hidden === true ||
      hiddenTags.has(tag) ||
      inline?.display === "none";
    const display = hidden
      ? "none"
      : inline?.display || (blockTags.has(tag) ? "block" : "inline");
    let visibility = inline?.visibility || "";
    let pointerEvents = inline?.pointerEvents || "";
    if (!visibility || !pointerEvents) {
      let cur = el.parentElement;
      while (cur && (!visibility || !pointerEvents)) {
        if (cur.hasAttribute("style")) {
          const curStyle = cur.style;
          if (!visibility && curStyle.visibility)
            visibility = curStyle.visibility;
          if (!pointerEvents && curStyle.pointerEvents)
            pointerEvents = curStyle.pointerEvents;
        }
        cur = cur.parentElement;
      }
    }
    visibility ||= "visible";
    pointerEvents ||= "auto";
    if (!inline) {
      const style = Object.create(baseStyleProto);
      style.display = display;
      if (visibility !== "visible") style.visibility = visibility;
      if (pointerEvents !== "auto") style.pointerEvents = pointerEvents;
      return style as CSSStyleDeclaration;
    }
    let overrides: Record<string | symbol, unknown> | undefined;
    return new Proxy(inline, {
      set(_target, prop, value) {
        overrides ??= {};
        overrides[prop] = value;
        if (prop === "padding" && typeof value === "string") {
          overrides.paddingTop = value;
          overrides.paddingRight = value;
          overrides.paddingBottom = value;
          overrides.paddingLeft = value;
        }
        return true;
      },
      get(target, prop) {
        if (overrides && prop in overrides) return overrides[prop];
        if (prop === "display") return display;
        if (prop === "visibility") return visibility;
        if (prop === "pointerEvents") return pointerEvents;
        if (prop === "content") return "none";
        if (prop === "getPropertyValue") {
          return (name: string) => {
            if (overrides && name in overrides) return String(overrides[name]);
            if (name === "display") return display;
            if (name === "visibility") return visibility;
            if (name === "pointer-events") return pointerEvents;
            if (name === "content") return "none";
            return target.getPropertyValue(name);
          };
        }
        const value = Reflect.get(target, prop, target);
        return typeof value === "function" ? value.bind(target) : value;
      },
    }) as CSSStyleDeclaration;
  }) as typeof window.getComputedStyle;
}

afterAll(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  onlineManager.setOnline(true);
  focusManager.setFocused(undefined);
  if (typeof window !== "undefined") {
    const timers = (window as unknown as Record<symbol, SavedTimers>)[
      savedTimersKey
    ];
    if (timers) {
      for (const [name, fn] of Object.entries(timers)) {
        Object.defineProperty(globalThis, name, {
          configurable: true,
          writable: true,
          value: fn,
        });
        Object.defineProperty(window, name, {
          configurable: true,
          writable: true,
          value: fn,
        });
      }
    }
  }
  if (typeof document !== "undefined") {
    window.getSelection?.()?.removeAllRanges();
    document.title = "";
    document.head.innerHTML = "";
    document.body.innerHTML = "";
    for (const attr of Array.from(document.documentElement.attributes)) {
      document.documentElement.removeAttribute(attr.name);
    }
    for (const attr of Array.from(document.body.attributes)) {
      document.body.removeAttribute(attr.name);
    }
  }
  if (typeof window !== "undefined") {
    const saved = (window as unknown as Record<symbol, SavedDescriptor[]>)[
      savedDescriptorsKey
    ];
    if (saved) {
      for (const [proto, prop, desc] of saved) {
        try {
          if (desc) Object.defineProperty(proto, prop, desc);
          else delete (proto as Record<PropertyKey, unknown>)[prop];
        } catch {
          // Ignore non-configurable properties.
        }
      }
    }
    try {
      window.localStorage?.clear();
      window.sessionStorage?.clear();
      window.history?.replaceState(null, "", "/");
    } catch {
      // Ignore storage/history restrictions.
    }
  }
  const g = globalThis as Record<string, unknown>;
  const mocker = g.__vitest_mocker__ as { reset?: () => void } | undefined;
  mocker?.reset?.();
  const worker = g.__vitest_worker__ as
    | {
        evaluatedModules?: {
          idToModuleMap?: Map<
            string,
            {
              promise?: unknown;
              exports?: unknown;
              evaluated?: boolean;
              importers?: Set<string>;
            }
          >;
        };
      }
    | undefined;
  const map = worker?.evaluatedModules?.idToModuleMap;
  if (map) {
    map.forEach((node, id) => {
      if (id.startsWith("mock:") || id.includes("/apps/a13n-harness-ui/src/")) {
        node.promise = undefined;
        node.exports = undefined;
        node.evaluated = false;
        node.importers?.clear();
      }
    });
  }
});
