import { afterEach, beforeEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import userEvent, {
  PointerEventsCheckLevel,
} from "@testing-library/user-event";

if (!(userEvent.setup as { __fast?: boolean }).__fast) {
  const originalSetup = userEvent.setup.bind(userEvent);
  const fastSetup = ((options?: Parameters<typeof userEvent.setup>[0]) =>
    originalSetup({
      pointerEventsCheck: PointerEventsCheckLevel.Never,
      ...options,
    })) as typeof userEvent.setup & { __fast?: boolean };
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
    }, 1);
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

beforeEach(() => {
  // jsdom has no layout APIs; floating controls use these to position and scroll.
  vi.stubGlobal("ResizeObserver", StubResizeObserver);
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.getAnimations = vi.fn(() => []);
});

afterEach(cleanup);
