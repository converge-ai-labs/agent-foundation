import {
  DocsBody,
  DocsDescription,
  DocsPage,
  DocsTitle,
  MarkdownCopyButton,
} from "fumadocs-ui/layouts/notebook/page";
import { getLayoutTabs } from "fumadocs-ui/layouts/shared";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { APIPage } from "@/components/api-page";
import { baseMetadata } from "@/components/document-layout";
import { getMDXComponents } from "@/components/mdx";
import { OpenMenu } from "@/components/page-actions";
import { PageFooter } from "@/components/page-footer";
import { withPageDocument } from "@/lib/openapi-page";
import { markdownUrl, site, sourceUrl } from "@/lib/site";
import { relativeLink } from "@/lib/relative-link";
import { type Locale, localeUrl } from "@/lib/i18n";
import { type DocsPage as SourcePage, indexable, source } from "@/lib/source";

const slots = { footer: PageFooter };

export function DocumentationPage({
  slug,
  locale,
}: {
  slug: string[];
  locale: Locale;
}) {
  const page = source.getPage(slug, locale);
  if (!page) notFound();

  if (page.type === "openapi") {
    return (
      <DocsPage full slots={slots} className="pb-16">
        <DocsTitle>{page.data.title}</DocsTitle>
        <DocsDescription>{page.data.description}</DocsDescription>
        <DocsBody>
          <APIPage {...withPageDocument(page.data.getOpenAPIPageProps())} />
        </DocsBody>
      </DocsPage>
    );
  }

  const MDX = page.data.body;
  const markdown = markdownUrl(page.slugs);
  const actionsBesideToc = !page.data.full && page.data.toc.length > 0;
  const actions = (className: string) => (
    <div
      className={`flex items-center gap-2 [&>button]:h-7 [&>button]:rounded-lg [&>button]:border-(--a13n-input-border) [&>button]:bg-transparent ${className}`}
    >
      <MarkdownCopyButton markdownUrl={markdown} />
      <OpenMenu
        markdownUrl={markdown}
        githubUrl={sourceUrl(`docs/${page.path}`)}
      />
    </div>
  );

  return (
    <DocsPage
      toc={page.data.toc}
      full={page.data.full}
      tableOfContent={
        actionsBesideToc ? { footer: actions("mt-6 ms-px") } : undefined
      }
      slots={slots}
      className="pb-16"
    >
      {/* Page actions follow the table of contents when it is shown; otherwise they sit at the
          title's right, and on phones they follow the description. */}
      <header className="grid gap-x-6 gap-y-2 pb-2 md:grid-cols-[1fr_auto]">
        <DocsTitle>{page.data.title}</DocsTitle>
        {actions(
          `max-md:order-last max-md:mt-2 md:mt-1 md:self-start ${actionsBesideToc ? "xl:hidden" : ""}`,
        )}
        <DocsDescription className="mb-0 md:col-span-2">
          {page.data.description}
        </DocsDescription>
      </header>
      <DocsBody>
        <MDX components={getMDXComponents({ a: relativeLink(page) }, locale)} />
      </DocsBody>
    </DocsPage>
  );
}

/**
 * A section's landing page adds the section's navigation tagline, and a page inside a section
 * names that section, so search results tell `Harness` from `Service` pages of one name.
 */
function metadataTitle(page: SourcePage, locale: Locale) {
  const tagline = getLayoutTabs(source.getPageTree(locale)).find(
    (tab) => tab.url === page.url,
  )?.description;
  if (typeof tagline === "string") return `${page.data.title}: ${tagline}`;
  for (let depth = page.slugs.length - 1; depth > 0; depth--) {
    const section = source.getPage(page.slugs.slice(0, depth), locale);
    if (section) return `${page.data.title} | ${section.data.title}`;
  }
  return page.data.title;
}

/** Operations whose OpenAPI entry has no description are described by their endpoint. */
function metadataDescription(page: SourcePage, locale: Locale) {
  if (page.data.description || page.type !== "openapi")
    return page.data.description;
  const [operation] = page.data.getOpenAPIPageProps().operations ?? [];
  if (!operation) return undefined;
  const endpoint = `${operation.method.toUpperCase()} ${operation.path}`;
  return locale === "zh-CN"
    ? `${page.data.title}：a13n Service HTTP API 的 ${endpoint} 接口参考，包含请求参数、响应结构与调用示例。`
    : `${page.data.title}: reference for ${endpoint} in the a13n Service HTTP API, with request parameters, response schemas, and example calls.`;
}

export function pageMetadata(slug: string[], locale: Locale): Metadata {
  const page = source.getPage(slug, locale);
  if (!page) notFound();
  const title = metadataTitle(page, locale);
  const description = metadataDescription(page, locale);
  const reference = page.type === "openapi";
  return {
    title,
    description,
    alternates: {
      canonical: page.url,
      languages: reference
        ? undefined
        : {
            en: localeUrl(page.url, "en"),
            // Simplified Chinese for readers in every region, not only mainland China.
            "zh-Hans": localeUrl(page.url, "zh-CN"),
            "x-default": localeUrl(page.url, "en"),
          },
    },
    robots: indexable(page, locale)
      ? undefined
      : { index: false, follow: true },
    // Next replaces the layout's Open Graph object, so keep its site fields.
    openGraph: {
      ...baseMetadata.openGraph,
      title: `${title} | ${site.name}`,
      description,
      url: page.url,
      locale: locale === "zh-CN" ? "zh_CN" : "en_US",
      alternateLocale: locale === "zh-CN" ? "en_US" : "zh_CN",
    },
    twitter: {
      ...baseMetadata.twitter,
      title: `${title} | ${site.name}`,
      description,
    },
  };
}

export function pageParams(locale: Locale) {
  return source
    .getPages(locale)
    .filter((page) => page.slugs.length > 0)
    .map((page) => ({ slug: page.slugs }));
}
