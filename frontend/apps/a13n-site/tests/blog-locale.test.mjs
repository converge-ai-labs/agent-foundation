import { JSDOM } from "jsdom";
import { expect, test, vi } from "vitest";
import { mountBlogLocale } from "../src/blog-locale.ts";

function page({
  languages,
  language,
  webdriver,
  stored = null,
  other = "zh-CN",
} = {}) {
  const alternate = other === "en" ? "/blog/post/" : "/blog/zh-CN/post/";
  const { window } = new JSDOM(
    `<html lang="${other === "en" ? "zh-CN" : "en"}"><details class="locale-switch"><summary>Language</summary><a href="${alternate}" data-blog-locale="${other}">Switch</a><a href="/blog/ja/post/" data-blog-locale="ja">日本語</a></details>`,
    {
      url: `https://a13n.dev/blog/${other === "en" ? "zh-CN/" : ""}post/?src=link#heading`,
    },
  );
  const link = window.document.querySelector("a");
  link.addEventListener("click", (event) => event.preventDefault());
  const replace = vi.fn();
  const setItem = vi.fn();
  return {
    link,
    replace,
    setItem,
    browser: {
      document: window.document,
      location: {
        search: window.location.search,
        hash: window.location.hash,
        replace,
      },
      navigator: { languages, language: language ?? "en-US", webdriver },
      localStorage: { getItem: vi.fn(() => stored), setItem },
      addEventListener: window.addEventListener.bind(window),
    },
  };
}

test.each([
  { languages: ["zh-HK", "en"], language: "en-US" },
  { languages: [], language: "zh" },
])(
  "first-time visitors preferring Chinese keep query and section on redirect (%o)",
  (navigator) => {
    const { browser, replace, setItem } = page(navigator);
    mountBlogLocale(browser);
    expect(replace).toHaveBeenCalledExactlyOnceWith(
      "https://a13n.dev/blog/zh-CN/post/?src=link#heading",
    );
    expect(setItem).not.toHaveBeenCalled();
  },
);

test.each([
  { languages: ["en-US", "zh-CN"] },
  { languages: ["zh-CN"], stored: "en" },
  { languages: ["zh-CN"], stored: "zh-CN" },
  { languages: ["zh-CN"], webdriver: true },
  { languages: ["en-US"], other: "en" },
])(
  "explicit preference, automation, non-Chinese or directly loaded Chinese pages stay put (%o)",
  (options) => {
    const { browser, replace } = page(options);
    mountBlogLocale(browser);
    expect(replace).not.toHaveBeenCalled();
  },
);

test.each([
  ["en", "/blog/post/"],
  ["zh-CN", "/blog/zh-CN/post/"],
])(
  "the switch to %s persists choice and keeps the current fragment",
  (other, path) => {
    const { browser, link, setItem } = page({ other });
    mountBlogLocale(browser);
    expect(link.getAttribute("href")).toBe(`${path}?src=link#heading`);
    browser.location.hash = "#new-heading";
    link.click();
    expect(link.getAttribute("href")).toBe(`${path}?src=link#new-heading`);
    expect(setItem).toHaveBeenCalledExactlyOnceWith("a13n:blog-locale", other);
  },
);

test("an unavailable storage API leaves normal links usable", () => {
  const { browser, link, replace } = page({ languages: ["zh-CN"] });
  Object.defineProperty(browser, "localStorage", {
    get() {
      throw new Error("storage disabled");
    },
  });
  mountBlogLocale(browser);
  link.click();
  expect(replace).not.toHaveBeenCalled();
  expect(link.getAttribute("href")).toBe("/blog/zh-CN/post/?src=link#heading");
});

test("prefers an available non-Chinese edition and keeps explicit alternate links usable", () => {
  const { browser, replace } = page({ languages: ["ja-JP", "en-US"] });
  mountBlogLocale(browser);
  expect(replace).toHaveBeenCalledExactlyOnceWith(
    "https://a13n.dev/blog/ja/post/?src=link#heading",
  );
  expect(
    browser.document
      .querySelector('[data-blog-locale="zh-CN"]')
      .getAttribute("href"),
  ).toBe("/blog/zh-CN/post/?src=link#heading");
});
