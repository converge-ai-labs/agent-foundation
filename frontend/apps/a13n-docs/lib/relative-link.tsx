import defaultMdxComponents from "fumadocs-ui/mdx";
import type { ComponentProps } from "react";
import { defaultLocale, isLocale } from "./i18n";
import { type DocsPage, publishedUrl, source } from "./source";

// A bare Markdown file link such as `replay.md#errors`, which GitHub also resolves.
const BARE_FILE_LINK = /^[^./#][^:]*\.mdx?(#|$)/;

/** Resolves Markdown links to published translations, then to their English originals. */
export function relativeLink(page: DocsPage) {
  const canonical = source.getPage(page.slugs, defaultLocale);
  const locale =
    page.locale && isLocale(page.locale) ? page.locale : defaultLocale;
  const Link = defaultMdxComponents.a;
  return function DocLink({ href, ...props }: ComponentProps<"a">) {
    if (href) {
      if (BARE_FILE_LINK.test(href)) href = `./${href}`;
      if (href.startsWith("./") || href.startsWith("../")) {
        const localized = source.resolveHref(href, page);
        href =
          localized === href && canonical
            ? source.resolveHref(href, canonical)
            : localized;
      } else {
        href = publishedUrl(href, locale);
      }
    }
    return <Link href={href} {...props} />;
  };
}
