import { afterAll, afterEach, beforeEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import userEvent, {
  PointerEventsCheckLevel,
} from "@testing-library/user-event";

const FAST_TYPE_INPUT_TYPES = new Set([
  "",
  "text",
  "search",
  "url",
  "email",
  "password",
  "tel",
]);

if (!(userEvent.setup as { __fast?: boolean }).__fast) {
  const originalSetup = userEvent.setup.bind(userEvent);
  const fastSetup = ((options?: Parameters<typeof userEvent.setup>[0]) => {
    const user = originalSetup({
      pointerEventsCheck: PointerEventsCheckLevel.Never,
      ...options,
    });
    const origType = user.type.bind(user);
    user.type = async (element, text, typeOptions) => {
      if (
        text.length > 1 &&
        typeOptions?.initialSelectionStart === undefined &&
        typeOptions?.initialSelectionEnd === undefined &&
        !text.includes("{") &&
        !text.includes("[") &&
        ((element instanceof HTMLInputElement &&
          FAST_TYPE_INPUT_TYPES.has(element.type)) ||
          element instanceof HTMLTextAreaElement)
      ) {
        if (!typeOptions?.skipClick && document.activeElement !== element) {
          await user.click(element);
        }
        await user.paste(text);
        return;
      }
      return origType(element, text, typeOptions);
    };
    return user;
  }) as typeof userEvent.setup & { __fast?: boolean };
  fastSetup.__fast = true;
  Object.assign(userEvent, { setup: fastSetup });
}

const HIDDEN_TAGS = new Set([
  "AREA",
  "BASE",
  "BASEFONT",
  "DATALIST",
  "HEAD",
  "LINK",
  "META",
  "NOEMBED",
  "NOFRAMES",
  "PARAM",
  "RP",
  "SCRIPT",
  "SOURCE",
  "STYLE",
  "TEMPLATE",
  "TITLE",
  "TRACK",
]);
const BLOCK_TAGS = new Set([
  "ADDRESS",
  "ARTICLE",
  "ASIDE",
  "BLOCKQUOTE",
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
  "LI",
  "MAIN",
  "NAV",
  "OL",
  "P",
  "PRE",
  "SECTION",
  "SUMMARY",
  "UL",
]);
const PSEUDO_EMPTY = {
  content: "none",
  display: "inline",
  visibility: "visible",
  getPropertyValue(name: string) {
    if (name === "content") return "none";
    if (name === "display") return "inline";
    if (name === "visibility") return "visible";
    return "";
  },
} as unknown as CSSStyleDeclaration;

function makeStyle(display: string, visibility: string): CSSStyleDeclaration {
  return {
    display,
    visibility,
    content: "none",
    pointerEvents: "auto",
    opacity: "1",
    overflow: "visible",
    overflowX: "visible",
    overflowY: "visible",
    position: "static",
    animationName: "none",
    animationDuration: "0s",
    transitionDuration: "0s",
    transform: "none",
    zIndex: "auto",
    direction: "ltr",
    getPropertyValue(name: string) {
      if (name === "display") return display;
      if (name === "visibility") return visibility;
      if (name === "content") return "none";
      if (name === "pointer-events") return "auto";
      if (name === "opacity") return "1";
      if (name === "position") return "static";
      if (name === "animation-name") return "none";
      if (name === "transition-duration") return "0s";
      if (name === "direction") return "ltr";
      return "";
    },
  } as unknown as CSSStyleDeclaration;
}

function makeInlineStyle(
  inline: CSSStyleDeclaration,
  defaultDisplay: string,
  inheritedVisibility: string,
): CSSStyleDeclaration {
  const display = inline.display || defaultDisplay;
  const visibility = inline.visibility || inheritedVisibility;
  const overflow = inline.overflow || "visible";
  const overflowX = inline.overflowX || overflow;
  const overflowY = inline.overflowY || overflow;
  const pointerEvents = inline.pointerEvents || "auto";
  const opacity = inline.opacity || "1";
  const position = inline.position || "static";
  const animationName = inline.animationName || "none";
  const animationDuration = inline.animationDuration || "0s";
  const transitionDuration = inline.transitionDuration || "0s";
  const transform = inline.transform || "none";
  const zIndex = inline.zIndex || "auto";
  const direction = inline.direction || "ltr";
  return {
    display,
    visibility,
    content: inline.content || "none",
    pointerEvents,
    opacity,
    overflow,
    overflowX,
    overflowY,
    position,
    animationName,
    animationDuration,
    transitionDuration,
    transform,
    zIndex,
    direction,
    getPropertyValue(name: string) {
      const own = inline.getPropertyValue(name);
      if (own) return own;
      switch (name) {
        case "display":
          return display;
        case "visibility":
          return visibility;
        case "content":
          return "none";
        case "pointer-events":
          return pointerEvents;
        case "opacity":
          return opacity;
        case "overflow":
          return overflow;
        case "overflow-x":
          return overflowX;
        case "overflow-y":
          return overflowY;
        case "position":
          return position;
        case "animation-name":
          return animationName;
        case "animation-duration":
          return animationDuration;
        case "transition-duration":
          return transitionDuration;
        case "transform":
          return transform;
        case "z-index":
          return zIndex;
        case "direction":
          return direction;
        default:
          return "";
      }
    },
  } as unknown as CSSStyleDeclaration;
}

const STYLE_BLOCK = makeStyle("block", "visible");
const STYLE_INLINE = makeStyle("inline", "visible");
const STYLE_NONE = makeStyle("none", "visible");

function installFastComputedStyle() {
  if (typeof window === "undefined") return;
  const orig = window.getComputedStyle.bind(window);
  if ((orig as { __fast?: boolean }).__fast) return;
  const fast = function getComputedStyle(
    el: Element,
    pseudoElt?: string | null,
  ): CSSStyleDeclaration {
    if (document.styleSheets.length > 0) {
      return orig(el, pseudoElt);
    }
    if (pseudoElt) return PSEUDO_EMPTY;
    const tag = el.tagName;
    const isHidden =
      HIDDEN_TAGS.has(tag) ||
      el.hasAttribute("hidden") ||
      (tag === "DIALOG" && !el.hasAttribute("open"));
    const defaultDisplay = isHidden
      ? "none"
      : BLOCK_TAGS.has(tag)
        ? "block"
        : "inline";
    let visibility = "visible";
    for (let cur = el.parentElement; cur; cur = cur.parentElement) {
      if (cur.hasAttribute("style")) {
        const s = cur.style;
        if (s.visibility) {
          visibility = s.visibility;
          break;
        }
      }
    }
    if (el.hasAttribute("style")) {
      const inline = (el as HTMLElement).style;
      if (inline && inline.length > 0) {
        return makeInlineStyle(inline, defaultDisplay, visibility);
      }
    }
    if (visibility === "visible") {
      return isHidden
        ? STYLE_NONE
        : BLOCK_TAGS.has(tag)
          ? STYLE_BLOCK
          : STYLE_INLINE;
    }
    return makeStyle(defaultDisplay, visibility);
  } as typeof window.getComputedStyle & { __fast?: boolean };
  fast.__fast = true;
  window.getComputedStyle = fast;
  globalThis.getComputedStyle = fast;
}
installFastComputedStyle();

function installFastAnimationFrame() {
  if (typeof window === "undefined") return;
  if ((window.requestAnimationFrame as { __fast?: boolean }).__fast) return;
  let nextId = 1;
  const pending = new Map<number, ReturnType<typeof setTimeout>>();
  const fastRaf = ((cb: FrameRequestCallback) => {
    const id = nextId++;
    const timer = setTimeout(() => {
      pending.delete(id);
      cb(performance.now());
    }, 4);
    pending.set(id, timer);
    return id;
  }) as typeof window.requestAnimationFrame & { __fast?: boolean };
  const fastCancel = (id: number) => {
    const timer = pending.get(id);
    if (timer !== undefined) {
      pending.delete(id);
      clearTimeout(timer);
    }
  };
  fastRaf.__fast = true;
  window.requestAnimationFrame = fastRaf;
  globalThis.requestAnimationFrame = fastRaf;
  window.cancelAnimationFrame = fastCancel;
  globalThis.cancelAnimationFrame = fastCancel;
}
installFastAnimationFrame();

const StubResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
const stubMatchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener() {},
  removeListener() {},
  addEventListener() {},
  removeEventListener() {},
  dispatchEvent: () => true,
});

afterEach(cleanup);
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", StubResizeObserver);
  vi.stubGlobal("matchMedia", stubMatchMedia);
  // jsdom has no layout; CodeMirror still measures ranges during its lifecycle.
  Range.prototype.getClientRects = vi.fn(() => [] as unknown as DOMRectList);
  Range.prototype.getBoundingClientRect = vi.fn(() => new DOMRect());
  Element.prototype.getAnimations = vi.fn(() => []);
  Element.prototype.scrollIntoView = vi.fn();
});

// Under isolate: false, share jsdom and node_modules/a13n-ui across files in a
// worker while resetting per-file vi.mock registrations, app src/ module state,
// and DOM/storage globals so files cannot leak mocks or state into each other.
afterAll(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  if (typeof document !== "undefined") {
    document.head.innerHTML = "";
    document.body.innerHTML = "";
  }
  if (typeof localStorage !== "undefined") localStorage.clear();
  if (typeof sessionStorage !== "undefined") sessionStorage.clear();
  if (typeof window !== "undefined") {
    try {
      window.history.replaceState(null, "", "/");
    } catch {
      // Ignore non-resettable origins in tests that mutated location.
    }
  }
  const mocker = (
    globalThis as {
      __vitest_mocker__?: {
        reset(): void;
        evaluatedModules?: {
          idToModuleMap: Map<
            string,
            {
              id: string;
              file?: string | null;
              meta?: Record<string, unknown>;
              mockedExports?: unknown;
              importers?: Set<string>;
            }
          >;
          invalidateModule(mod: unknown): void;
        };
      };
    }
  ).__vitest_mocker__;
  if (!mocker) return;
  mocker.reset();
  const evaluated = mocker.evaluatedModules;
  if (!evaluated) return;
  for (const [id, mod] of evaluated.idToModuleMap) {
    const file = mod.file ?? id;
    if (
      id.startsWith("mock:") ||
      mod.mockedExports !== undefined ||
      (mod.meta && "mockedModule" in mod.meta) ||
      (file.includes("/apps/a13n-console/src/") &&
        !file.endsWith("/shared/forms/validation.ts") &&
        !file.endsWith(".json") &&
        !file.endsWith(".css")) ||
      (file.includes("/apps/a13n-console/tests/") &&
        !file.endsWith("/tests/setup.ts"))
    ) {
      evaluated.invalidateModule(mod);
      mod.mockedExports = undefined;
    }
  }
});
