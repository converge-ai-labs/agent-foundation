// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import {
  applyDesktopChrome,
  hasDesktopTitlebar,
  titlebarLayout,
} from "./index";

afterEach(() => {
  delete window.a13nDesktop;
});

it("keeps the standard layout in browsers and shells using a system titlebar", () => {
  const root = document.createElement("html");
  applyDesktopChrome(root);
  expect(root.hasAttribute("data-desktop")).toBe(false);
  window.a13nDesktop = { platform: "win32" };
  applyDesktopChrome(root);
  expect(root.dataset.desktop).toBe("win32");
  expect(hasDesktopTitlebar()).toBe(false);
  expect(titlebarLayout(true)).toBeUndefined();
  expect(root.hasAttribute("data-titlebar")).toBe(false);
});

it("uses the platform defaults for an empty titlebar and accepts explicit zero insets", () => {
  const root = document.createElement("html");
  window.a13nDesktop = { platform: "darwin", titlebar: {} };
  applyDesktopChrome(root);
  expect(hasDesktopTitlebar()).toBe(true);
  expect(root.dataset.titlebar).toBe("");
  expect(root.style.length).toBe(0);
  window.a13nDesktop.titlebar = { height: 40, insetLeft: 0, insetRight: 138 };
  applyDesktopChrome(root);
  const value = (name: string) =>
    root.style.getPropertyValue(`--desktop-titlebar-${name}`);
  expect([value("height"), value("inset-left"), value("inset-right")]).toEqual([
    "40px",
    "0px",
    "138px",
  ]);
});

it.each([
  ["darwin", { height: 38, insetLeft: 84 }, "integrated"],
  ["win32", { height: 38, insetLeft: 0, insetRight: 138 }, "standalone"],
  ["win32", {}, "standalone"],
  ["linux", {}, "integrated"],
  ["linux", { insetLeft: 76, insetRight: 0 }, "integrated"],
  ["linux", { insetRight: 96 }, "standalone"],
  ["linux", { insetLeft: 38, insetRight: 76 }, "standalone"],
  ["win32", { layout: "integrated", insetRight: 138 }, "integrated"],
  ["darwin", { layout: "standalone" }, "standalone"],
  ["linux", { layout: "standalone" }, "standalone"],
] as const)("resolves %s titlebar %j as %s", (platform, titlebar, layout) => {
  window.a13nDesktop = { platform, titlebar };
  expect(titlebarLayout(false)).toBe(layout);
  expect(titlebarLayout(true)).toBe(layout);
});
