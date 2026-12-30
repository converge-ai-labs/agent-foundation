import { readFile } from "node:fs/promises";
import { join } from "node:path";
import {
  rehypeCodeDefaultOptions,
  remarkMdxMermaid,
} from "fumadocs-core/mdx-plugins";
import type { Node } from "fumadocs-core/page-tree";
import { llms, loader, type InferPageType } from "fumadocs-core/source";
import { metaSchema, pageSchema } from "fumadocs-core/source/schema";
import { applyMdxPreset } from "fumadocs-mdx/config";
import { defineDocs } from "fumadocs-mdx/macro";
import { createOpenAPI } from "fumadocs-openapi/server";
import { createElement, Fragment } from "react";
import { z } from "zod";
import { codeThemes } from "a13n-ui/code-theme";
import { transformerLanguageTitle } from "./code-blocks";
import { icon } from "./icons";
import {
  activeLocales,
  defaultLocale,
  i18n,
  localeUrl,
  type Locale,
} from "./i18n";
import openapiChinese from "./locales/openapi.zh-CN.json";
import { translateOpenAPI } from "./translate-openapi";
import { remarkTranslationHeadings } from "./remark-translation-headings";
import { remarkAlerts } from "./remark-alerts";
import { remarkExplicitAnchors } from "./remark-explicit-anchors";
import {
  absoluteDocLink,
  canonicalUrl,
  referenceFiles,
  rewriteMarkdownLinks,
} from "./site";

const docs = defineDocs({
  dir: "../../../docs",
  docs: {
    // `sidebarTitle` shortens a navigation label without changing the page title.
    schema: pageSchema.extend({ sidebarTitle: z.string().optional() }),
    postprocess: { includeProcessedMarkdown: true },
    mdxOptions: applyMdxPreset({
      remarkPlugins: (plugins) => [
        remarkTranslationHeadings,
        remarkExplicitAnchors,
        ...plugins,
        remarkAlerts,
        remarkMdxMermaid,
      ],
      rehypeCodeOptions: {
        themes: codeThemes,
        transformers: [
          ...(rehypeCodeDefaultOptions.transformers ?? []),
          transformerLanguageTitle,
        ],
      },
    }),
  },
  meta: { schema: metaSchema },
});

// The exported document names no server; examples target the local quickstart deployment.
const serviceDocument = {
  ...JSON.parse(
    await readFile(
      join(process.cwd(), "../../..", referenceFiles["service-openapi.json"]),
      "utf8",
    ),
  ),
  servers: [
    {
      url: "http://127.0.0.1:8080",
      description: "Local quickstart deployment",
    },
  ],
};

export const openapi = createOpenAPI({ input: { service: serviceDocument } });

export const serviceApiReference = "/a13n-service/api-reference";
export const localizedApiLocale = "zh-CN";

const apiSource = await openapi.staticSource({
  baseDir: serviceApiReference.slice(1),
  per: "operation",
  // Untagged operations are the process probes (`/healthz`, `/readyz`).
  groupBy: (entry) =>
    entry.type === "operation"
      ? (serviceDocument.paths[entry.item.path]?.[entry.item.method]
          ?.tags?.[0] ?? "health")
      : "webhooks",
  // Readable URLs from operation summaries, such as `runs/create-run`.
  name: (entry) =>
    entry.info.title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, ""),
  meta: true,
});
const apiTranslations: Record<string, string> = {
  ...openapiChinese,
  "Local quickstart deployment": "本地快速入门部署",
};
const localizedDocument = translateOpenAPI(serviceDocument, apiTranslations);
const apiFolderNames: Record<string, string> = {
  agents: "Agent",
  assets: "资源包",
  sessions: "会话",
  threads: "线程",
  runs: "执行",
  items: "条目",
  models: "模型",
  workspaces: "工作空间",
  organizations: "组织",
  connections: "连接",
  skills: "Skill",
  environments: "环境",
  memories: "记忆",
  files: "文件",
  health: "健康检查",
  uploads: "上传",
  users: "用户",
  auth: "认证",
  identity: "身份",
  webhooks: "Webhook",
  providers: "Provider",
  subscriptions: "订阅",
  tenancy: "租户管理",
  usage: "用量",
  "desktop-assistance": "桌面协助",
  findings: "执行诊断",
  "memory-spaces": "记忆空间",
  "memory-organizations": "记忆组织",
  "connector-events": "连接器事件",
  "egress-credentials": "出站凭证",
  realtime: "实时接口",
  "metrics-dashboards": "指标仪表盘",
  "metrics-data-sources": "指标数据源",
  "monitoring-devices": "监控设备",
  schedules: "定时计划",
};

const chineseApiFiles: typeof apiSource.files = apiSource.files.map((file) => {
  const path = file.path.replace(/(\.[^/.]+)$/, `.${localizedApiLocale}$1`);
  if (file.type === "meta")
    return {
      ...file,
      path,
      data: {
        ...file.data,
        title: file.data.title
          ? (apiFolderNames[file.data.title] ?? file.data.title)
          : undefined,
      },
    };
  return {
    ...file,
    path,
    data: {
      ...file.data,
      title: file.data.title
        ? (apiTranslations[file.data.title] ?? file.data.title)
        : undefined,
      description: file.data.description
        ? (apiTranslations[file.data.description] ?? file.data.description)
        : undefined,
      structuredData: {
        headings: file.data.structuredData.headings.map((heading) => ({
          ...heading,
          content: apiTranslations[heading.content] ?? heading.content,
        })),
        contents: file.data.structuredData.contents.map((content) => ({
          ...content,
          content: apiTranslations[content.content] ?? content.content,
        })),
      },
      getOpenAPIPageProps() {
        const props = file.data.getOpenAPIPageProps();
        return {
          ...props,
          payload: { ...props.payload, bundled: localizedDocument },
        };
      },
    },
  };
});

const localizedApiSource: typeof apiSource = {
  files: [...apiSource.files, ...chineseApiFiles],
};

export const source = loader({
  baseUrl: "/",
  i18n,
  source: {
    docs: docs.toFumadocsSource(),
    openapi: localizedApiSource,
  },
  icon,
  plugins: ({ typedPlugin }) => [
    typedPlugin({
      name: "navigation-labels",
      transformPageTree: {
        // API reference folders are named by lowercase OpenAPI tags.
        folder(node, folderPath) {
          if (
            folderPath.startsWith("a13n-service/api-reference/") &&
            typeof node.name === "string"
          ) {
            node.name = node.name.charAt(0).toUpperCase() + node.name.slice(1);
          }
          return node;
        },
        file(node, filePath) {
          const file = filePath ? this.storage.read(filePath) : undefined;
          if (file?.format !== "page") return node;
          if (file.type === "docs" && file.data.sidebarTitle) {
            node.name = file.data.sidebarTitle;
          }
          // Every page serializes the navigation, so operations get a bare
          // method badge that `global.css` styles.
          const method =
            file.type === "openapi" ? file.data._openapi.method : undefined;
          if (method) {
            node.name = createElement(
              Fragment,
              null,
              node.name,
              " ",
              createElement(
                "span",
                { "data-method": method },
                method.toUpperCase(),
              ),
            );
          }
          return node;
        },
      },
    }),
  ],
});

export type DocsPage = InferPageType<typeof source>;

/**
 * Whether search engines should index the page. A translated API reference page repeats
 * the English one except for a few sentences: names, types, and examples are not translated.
 */
export function indexable(page: DocsPage, locale: string) {
  return page.type !== "openapi" || locale === i18n.defaultLanguage;
}

/** Real routes only; partial locales never publish English fallback copies. */
export function publishedPages(slug: string[]) {
  return activeLocales.flatMap((locale) => {
    const page = source.getPage(slug, locale);
    return page ? [{ locale, page }] : [];
  });
}

/** Share navigation across slug changes without shipping a route matrix for the whole site. */
export function navigationLocales(locale: Locale) {
  const groups = new Map<string, { locales: Locale[]; paths: string[] }>();
  for (const page of source.getPages(locale)) {
    const locales = publishedPages(page.slugs).map((entry) => entry.locale);
    const key = locales.join(",");
    const group = groups.get(key) ?? { locales, paths: [] };
    group.paths.push(localeUrl(page.url, defaultLocale));
    groups.set(key, group);
  }
  const [common, ...exceptions] = [...groups.values()].sort(
    (a, b) => b.paths.length - a.paths.length,
  );
  return {
    common: common?.locales ?? [],
    exceptions: Object.fromEntries(
      exceptions.flatMap(({ paths, locales }) =>
        paths.map((path) => [path, locales]),
      ),
    ),
  };
}

/** Localize an internal URL only when that translation will actually be exported. */
export function publishedUrl(url: string, locale: Locale) {
  if (
    !activeLocales.includes(locale) ||
    !url.startsWith("/") ||
    url.startsWith("//")
  )
    return url;
  const localized = localeUrl(url, locale);
  const path = localized.split(/[?#]/, 1)[0].replace(/\/$/, "") || "/";
  return source.getPageByUrl(path, locale)
    ? localized
    : localeUrl(url, defaultLocale);
}

// A bare Markdown link such as `replay.md#errors` also works on GitHub.
const BARE_FILE_LINK = /^[^./#][^:]*\.mdx?$/;

/** Resolve source file paths in the current edition, then in the English original. */
export function resolveRelativeDocLink(href: string, page: DocsPage) {
  const path = href.split(/[?#]/, 1)[0];
  const relative = BARE_FILE_LINK.test(path) ? `./${path}` : path;
  if (!relative.startsWith("./") && !relative.startsWith("../")) return href;
  let resolved = source.resolveHref(relative, page);
  if (resolved === relative && page.locale !== defaultLocale) {
    const canonical = source.getPage(page.slugs, defaultLocale);
    if (canonical) resolved = source.resolveHref(relative, canonical);
  }
  return resolved === relative ? href : `${resolved}${href.slice(path.length)}`;
}

function absoluteLink(href: string) {
  return absoluteDocLink(href, (path) => !!source.getPageByUrl(path));
}

export const docsLlms = llms(source, {
  async renderPage(page) {
    if (page.type !== "docs") return "";
    const markdown = `# ${page.data.title}\n\nSource: <${canonicalUrl(page.url)}>\n\n${await page.data.getText("processed")}`;
    return rewriteMarkdownLinks(markdown, (href) =>
      absoluteLink(resolveRelativeDocLink(href, page)),
    );
  },
});

export async function docsLlmsIndex() {
  const reference: Node[] = [];
  // Move the API subtree as a unit, preserving the navigation order within both sections.
  function guideNodes(nodes: Node[]): Node[] {
    return nodes.flatMap((node) => {
      const url =
        node.type === "folder"
          ? node.index?.url
          : node.type === "page"
            ? node.url
            : undefined;
      if (url === serviceApiReference) {
        reference.push(node);
        return [];
      }
      return [
        node.type === "folder"
          ? { ...node, children: guideNodes(node.children) }
          : node,
      ];
    });
  }
  const guides = guideNodes(source.getPageTree(defaultLocale).children);
  const render = (nodes: Node[]) =>
    Promise.all(nodes.map((node) => docsLlms.indexNode(node, defaultLocale)));
  const markdown = [
    "# a13n Documentation",
    "",
    "For English authored guides, `/docs/<path>/` maps to `/docs/md/<path>.md`, and `/docs/` maps to `/docs/md/index.md`. `/docs/llms-full.txt` collects the English authored guides. The Service HTTP API schema is at `/docs/reference/service-openapi.json`.",
    "",
    "## Documentation Guides",
    "",
    ...(await render(guides)),
    "",
    "## Optional",
    "",
    "Service HTTP API reference by resource and operation.",
    "",
    ...(await render(reference)),
    "",
  ].join("\n");
  return rewriteMarkdownLinks(markdown, absoluteLink);
}
