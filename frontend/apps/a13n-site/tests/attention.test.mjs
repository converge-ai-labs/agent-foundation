import { readFileSync } from "node:fs";
import { JSDOM } from "jsdom";
import { afterEach, expect, test, vi } from "vitest";
import { mountAttentionStages } from "../src/attention.ts";

const drawing = readFileSync(
  new URL(
    "../posts/partitioning-attention-in-one-repository/attention-stage.svg",
    import.meta.url,
  ),
  "utf8",
);

afterEach(() => {
  document.defaultView.close();
  vi.unstubAllGlobals();
});

function mount(lang = "en", reduced = false) {
  const { window } = new JSDOM(
    `<html lang="${lang}"><figure><div class="fig-scroll" role="img">${drawing}</div><figcaption>Caption</figcaption></figure>`,
    { pretendToBeVisual: true },
  );
  vi.stubGlobal("document", window.document);
  let observer;
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback) {
        observer = callback;
      }
      observe() {}
    },
  );
  const media = new window.EventTarget();
  media.matches = reduced;
  vi.stubGlobal("matchMedia", () => media);
  let now = 0;
  let frame;
  vi.stubGlobal("performance", { now: () => now });
  vi.stubGlobal("requestAnimationFrame", (callback) => {
    frame = callback;
    return 1;
  });
  vi.stubGlobal("cancelAnimationFrame", () => {
    frame = undefined;
  });
  const svg = document.querySelector("svg");
  expect(svg.dataset.act).toBeUndefined();
  expect(svg.textContent).toContain("04 Converged PR");
  mountAttentionStages();
  const inspector = document.querySelector(
    ".fig-scroll + .attention-inspector",
  );
  expect(inspector.nextElementSibling.tagName).toBe("FIGCAPTION");
  return {
    svg,
    inspector,
    buttons: [...inspector.querySelectorAll("button")],
    visible(value) {
      observer([{ intersectionRatio: value ? 1 : 0 }]);
    },
    reduce(value) {
      media.matches = value;
      media.dispatchEvent(new window.Event("change"));
    },
    advance(ms) {
      now += ms;
      const callback = frame;
      frame = undefined;
      callback?.(now);
    },
  };
}

test("plays one pass in view, accumulating local trace and settling on the reviewed candidate", () => {
  const {
    svg,
    buttons: [toggle],
    visible,
    advance,
  } = mount();
  expect(svg.classList.contains("ready")).toBe(false);
  expect(document.querySelectorAll('button[type="button"]')).toHaveLength(5);
  advance(8000);
  expect(svg.classList.contains("ready")).toBe(true);
  expect(svg.dataset.act).toBe("1");
  visible(true);
  advance(8500);
  const ticks = () => svg.querySelectorAll(".pf.thick.lit").length;
  expect(svg.dataset.act).toBe("3");
  expect(ticks()).toBe(1);
  visible(false);
  advance(9000);
  visible(true);
  advance(1400);
  expect(ticks()).toBe(2);
  advance(1400);
  expect(ticks()).toBe(3);
  advance(1400);
  expect(svg.dataset.act).toBe("4");
  const rework = svg.querySelector(".rework");
  const final = svg.querySelector('[data-cues="42"] circle').parentElement;
  expect(rework.classList.contains("lit")).toBe(false);
  advance(1400);
  expect(rework.classList.contains("lit")).toBe(true);
  expect(final.classList.contains("lit")).toBe(false);
  advance(3200);
  expect(rework.classList.contains("lit")).toBe(false);
  expect(final.classList.contains("lit")).toBe(true);
  expect(svg.dataset.beat).toBe("2");
  expect(toggle.textContent).toBe("Replay");
  visible(false);
  visible(true);
  advance(5000);
  expect(svg.dataset.act).toBe("4");
  toggle.click();
  expect(svg.dataset.act).toBe("1");
});

test("manual pause survives a visibility change; selecting an act completes its beats", () => {
  const {
    svg,
    buttons: [toggle, , design],
    visible,
    advance,
  } = mount();
  visible(true);
  advance(1500);
  toggle.click();
  visible(false);
  visible(true);
  advance(5000);
  expect(svg.dataset.beat).toBe("1");
  expect(toggle.textContent).toBe("Play");
  design.click();
  advance(6000);
  expect(design.getAttribute("aria-pressed")).toBe("true");
  expect(svg.dataset.beat).toBe("2");
  toggle.click();
  expect(svg.dataset.act).toBe("3");
});

test("reduced motion allows manual Chinese act selection and stops active playback on change", () => {
  const {
    svg,
    inspector,
    buttons: [toggle, , design],
    visible,
    advance,
    reduce,
  } = mount("zh-CN", true);
  visible(true);
  advance(6000);
  expect(toggle.hidden).toBe(true);
  expect(svg.dataset.act).toBe("1");
  expect(design.textContent).toBe("设计");
  design.click();
  expect(inspector.textContent).toContain("可测试的契约");
  reduce(false);
  expect(toggle.textContent).toBe("播放");
  toggle.click();
  advance(500);
  reduce(true);
  advance(5000);
  expect(svg.dataset.act).toBe("3");
  expect(svg.dataset.beat).toBe("2");
  expect(toggle.hidden).toBe(true);
});
