import { expect, test } from "vitest";
import { localeRedirects } from "../landing/redirects";
import { locales } from "../src/locales";

test("canonicalizes lowercase and uppercase locale aliases for published editions", () => {
  const { exact, dynamic } = localeRedirects(["en", "zh-CN"]);
  expect(exact).toEqual(
    expect.arrayContaining([
      "/zh-cn /zh-CN/ 301",
      "/PT-BR/ /pt-BR/ 301",
      "/JA /ja/ 301",
      "/ja /ja/ 301",
      "/docs/ja /docs/ja/ 301",
      "/docs/pt-br/ /docs/pt-BR/ 301",
      "/blog/zh-CN /blog/zh-CN/ 301",
      "/blog/ZH-CN/ /blog/zh-CN/ 301",
    ]),
  );
  expect(dynamic).toContain("/docs/PT-BR/* /docs/pt-BR/:splat 301");
  expect(dynamic).toContain("/blog/zh-cn/* /blog/zh-CN/:splat 301");
  const sources = [...exact, ...dynamic].map((rule) => rule.split(" ")[0]);
  expect(sources).not.toContain("/docs/PT-br/");
  expect(sources).not.toContain("/zh-CN/");
  expect(sources).not.toContain("/blog/zh-CN/");
  expect(
    sources.some((path) => path.toLowerCase().startsWith("/blog/pt-br")),
  ).toBe(false);
});

test("restores documentation sections in each locale without matching landing assets", () => {
  const { exact, dynamic } = localeRedirects(locales);
  for (const locale of locales.filter((locale) => locale !== "en")) {
    for (const section of ["a13n-service", "environments"]) {
      expect(exact).toContain(
        `/${locale}/${section} /docs/${locale}/${section}/ 301`,
      );
      expect(exact).toContain(
        `/${locale}/${section}/ /docs/${locale}/${section}/ 301`,
      );
    }
    const fallback = dynamic.filter((rule) => rule.startsWith(`/${locale}/`));
    expect(fallback).toEqual([
      `/${locale}/a13n-:section/* /docs/${locale}/a13n-:section/:splat 301`,
      `/${locale}/environments/* /docs/${locale}/environments/:splat 301`,
      `/${locale}/overview/* /docs/${locale}/overview/:splat 301`,
    ]);
  }
});
