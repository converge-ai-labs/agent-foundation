import { BLOG_PATH, blogPath } from "../blog/identity.ts";
import { homePath, locales, type Locale } from "../src/locales.ts";

function casings(locale: Locale) {
  return [...locale].reduce<string[]>(
    (values, char) => {
      const lower = char.toLowerCase();
      const upper = char.toUpperCase();
      return values.flatMap((value) =>
        lower === upper ? [value + char] : [value + lower, value + upper],
      );
    },
    [""],
  );
}

/** Cloudflare Pages matches case literally; aliases exist only for published editions. */
export function localeRedirects(blogLocales: Locale[]) {
  const exact: string[] = [];
  const nested: string[] = [];
  for (const locale of locales) {
    if (locale === "en") continue;
    for (const variant of casings(locale)) {
      const home = homePath(locale);
      exact.push(`/${variant} ${home} 301`);
      if (variant !== locale) exact.push(`/${variant}/ ${home} 301`);
      if (!blogLocales.includes(locale)) continue;
      const prefix = `${BLOG_PATH}${variant}`;
      const index = blogPath(locale);
      exact.push(`${prefix} ${index} 301`);
      if (variant !== locale) {
        exact.push(`${prefix}/ ${index} 301`);
        nested.push(`${prefix}/* ${index}:splat 301`);
      }
    }
  }
  return [
    "# Canonical locale paths (generated from the published editions).",
    ...exact,
    ...nested,
  ].join("\n");
}
