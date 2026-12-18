import type { MetadataRoute } from "next";
import { activeLocales } from "@/lib/i18n";
import { canonicalUrl } from "@/lib/site";
import { indexable, source } from "@/lib/source";

export const revalidate = false;

/** Every indexable page in every language, at the canonical URL its metadata declares. */
export default function sitemap(): MetadataRoute.Sitemap {
  return activeLocales.flatMap((locale) =>
    source
      .getPages(locale)
      .filter((page) => indexable(page, locale))
      .map((page) => ({ url: canonicalUrl(page.url) })),
  );
}
