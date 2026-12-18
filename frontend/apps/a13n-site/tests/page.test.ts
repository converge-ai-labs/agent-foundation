import { expect, test } from "vitest";
import { localeRedirects } from "../landing/redirects";

test("canonicalizes mixed-case locale URLs without redirecting any unpublished blog index", () => {
  const redirects = localeRedirects(["en", "zh-CN"]);
  expect(redirects).toContain("/zh-cn /zh-CN/ 301\n");
  expect(redirects).toContain("/PT-br/ /pt-BR/ 301\n");
  expect(redirects).toContain("/JA /ja/ 301\n");
  expect(redirects).toContain("/blog/zH-Cn/ /blog/zh-CN/ 301\n");
  expect(redirects).not.toMatch(/^\/(?:blog\/)?zh-CN\/\s/m);
  expect(redirects).not.toMatch(/^\/blog\/pt-br\b/im);
  expect(localeRedirects(["en", "zh-CN", "pt-BR"])).toContain(
    "/blog/pt-br /blog/pt-BR/ 301\n",
  );
});
