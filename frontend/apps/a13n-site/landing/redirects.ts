import { BLOG_PATH, blogPath } from "../blog/identity.ts";
import { docsPath, homePath, locales, type Locale } from "../src/locales.ts";

// These sections have published index pages in every locale. Overview only
// has nested pages. Restrict the fallback to docs namespaces: Pages redirects
// take precedence over assets such as /ja/social-preview.png.
const sectionIndexes = [
  "a13n-envd",
  "a13n-harness",
  "a13n-harness-ui",
  "a13n-logging",
  "a13n-service",
  "a13n-stream-protocol",
  "environments",
];
const sectionPatterns = ["a13n-:section", "environments", "overview"];

/** Cloudflare Pages matches case literally; aliases exist only for published editions. */
export function localeRedirects(blogLocales: readonly Locale[]) {
  const exact: string[] = [];
  const dynamic: string[] = [];
  for (const locale of locales) {
    if (locale === "en") continue;
    for (const variant of new Set([
      locale,
      locale.toLowerCase(),
      locale.toUpperCase(),
    ])) {
      const edition = (prefix: string, index: string, subpaths: boolean) => {
        exact.push(`${prefix} ${index} 301`);
        if (variant === locale) return;
        exact.push(`${prefix}/ ${index} 301`);
        if (subpaths) dynamic.push(`${prefix}/* ${index}:splat 301`);
      };
      edition(`/${variant}`, homePath(locale), false);
      edition(`/docs/${variant}`, docsPath(locale), locale.includes("-"));
      if (blogLocales.includes(locale))
        edition(`${BLOG_PATH}${variant}`, blogPath(locale), true);
    }
    for (const section of sectionIndexes) {
      const prefix = `/${locale}/${section}`;
      const index = `${docsPath(locale)}${section}/`;
      exact.push(`${prefix} ${index} 301`, `${prefix}/ ${index} 301`);
    }
    for (const section of sectionPatterns) {
      dynamic.push(
        `/${locale}/${section}/* ${docsPath(locale)}${section}/:splat 301`,
      );
    }
  }
  return { exact, dynamic };
}
