// @vitest-environment jsdom
import { afterEach, expect, it } from "vitest";
import { applyDesktopChrome, hasDesktopTitlebar } from "./index";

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
