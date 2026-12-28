import defaultMdxComponents from "fumadocs-ui/mdx";
import type { ComponentProps } from "react";
import { defaultLocale, isLocale } from "./i18n";
import { type DocsPage, publishedUrl, resolveRelativeDocLink } from "./source";

/** Resolves Markdown links to published translations, then to their English originals. */
export function relativeLink(page: DocsPage) {
  const locale =
    page.locale && isLocale(page.locale) ? page.locale : defaultLocale;
  const Link = defaultMdxComponents.a;
  return function DocLink({ href, ...props }: ComponentProps<"a">) {
    if (href) href = resolveRelativeDocLink(publishedUrl(href, locale), page);
    return <Link href={href} {...props} />;
  };
}
