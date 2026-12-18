import { defaultLocale, type Locale } from "@/lib/i18n";
import { canonicalUrl, site } from "@/lib/site";
import { type DocsPage, source } from "@/lib/source";

export function Breadcrumbs({
  page,
  locale,
}: {
  page: DocsPage;
  locale: Locale;
}) {
  const ancestors = page.slugs.flatMap((_, depth) => {
    const slug = page.slugs.slice(0, depth);
    const ancestor =
      source.getPage(slug, locale) ?? source.getPage(slug, defaultLocale);
    return ancestor ? [ancestor] : [];
  });
  const trail = [
    { name: site.name, item: site.website },
    ...[...ancestors, page].map((entry) => ({
      name: entry.data.title,
      item: canonicalUrl(entry.url),
    })),
  ];
  const data = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: trail.map((entry, index) => ({
      "@type": "ListItem",
      position: index + 1,
      ...entry,
    })),
  };
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{
        __html: JSON.stringify(data).replaceAll("<", "\\u003c"),
      }}
    />
  );
}
