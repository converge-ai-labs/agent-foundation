import { expect, test } from "vitest";
import { localeRedirects } from "../landing/redirects";

test("canonicalizes mixed-case locale URLs without redirecting any unpublished blog index", () => {
  const redirects = localeRedirects(["en", "zh-CN"]);
  expect(redirects).toContain("/zh-cn /zh-CN/ 301\n");
  expect(redirects).toContain("/PT-br/ /pt-BR/ 301\n");
  expect(redirects).toContain("/JA /ja/ 301\n");
  expect(redirects).toContain("/docs/ja /docs/ja/ 301\n");
  expect(redirects).toContain("/docs/pt-br/ /docs/pt-BR/ 301\n");
  expect(redirects.split("\n")).toContain(
    "/docs/PT-br/* /docs/pt-BR/:splat 301",
  );
  expect(redirects).not.toMatch(/^\/docs\/pt-BR\/(?:\*|\s)/m);
  expect(redirects).toContain("/blog/zH-Cn/ /blog/zh-CN/ 301\n");
  expect(redirects).not.toMatch(/^\/(?:blog\/)?zh-CN\/\s/m);
  expect(redirects).not.toMatch(/^\/blog\/pt-br\b/im);
  expect(localeRedirects(["en", "zh-CN", "pt-BR"])).toContain(
    "/blog/pt-br /blog/pt-BR/ 301\n",
  );
});
