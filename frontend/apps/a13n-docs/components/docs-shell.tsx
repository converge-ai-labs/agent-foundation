import type { ReactNode } from "react";
import { defaultLocale, type Locale } from "@/lib/i18n";
import { docsLabel } from "@/lib/ui-translations";
import type * as PageTree from "fumadocs-core/page-tree";
import { DocsLayout } from "fumadocs-ui/layouts/notebook";
import { DocsHeader } from "./docs-header";
import { PageLanguagesProvider } from "./language-switch";
import { site } from "@/lib/site";
import {
  localizedApiLocale,
  navigationLocales,
  publishedUrl,
  serviceApiReference,
  source,
} from "@/lib/source";

export function DocsShell({
  children,
  locale,
}: {
  children: ReactNode;
  locale: Locale;
}) {
  const { $ref: _, ...tree } = source.getPageTree(locale);
  return (
    <PageLanguagesProvider
      home={publishedUrl("/", locale)}
      availability={navigationLocales(locale)}
    >
      <DocsLayout
        tree={{
          ...tree,
          children: tree.children.map((node) => navigationNode(node, locale)),
        }}
        tabMode="navbar"
        nav={{ mode: "top" }}
        githubUrl={site.repository}
        slots={{ header: DocsHeader }}
      >
        {children}
      </DocsLayout>
    </PageLanguagesProvider>
  );
}

// Every page serializes the navigation, so it drops what the layout never reads:
// page descriptions and source refs (these only map pages between versioned tabs).
function navigationNode(node: PageTree.Node, locale: Locale): PageTree.Node {
  if (node.type === "page") {
    const { $ref: _, description: __, ...page } = node;
    return page;
  }
  if (node.type === "folder") {
    const { $ref, index, children, ...folder } = node;
    const navigation = children.map((child) => navigationNode(child, locale));
    if (
      $ref?.folder === "a13n-service" &&
      locale !== defaultLocale &&
      locale !== localizedApiLocale
    ) {
      navigation.push({
        type: "page",
        $id: `${locale}:service-api-reference-en`,
        name: docsLabel(locale, "English API reference"),
        url: serviceApiReference,
      });
    }
    return {
      ...folder,
      index: index && (navigationNode(index, locale) as PageTree.Item),
      children: navigation,
    };
  }
  return node;
}
