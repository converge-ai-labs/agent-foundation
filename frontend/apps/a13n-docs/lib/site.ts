import {
  fromMarkdown,
  type CompileContext,
  type Token,
} from "mdast-util-from-markdown";
import { basePath } from "./base-path.mjs";

export { basePath };

const origin = "https://a13n.dev";

export const site = {
  name: "a13n",
  website: `${origin}/`,
  description:
    "The open-source, self-hosted foundation for AI agents: the Harness library, the managed Service, and the Harness UI workbench.",
  url: `${origin}${basePath}`,
  repository: "https://github.com/converge-ai-labs/agent-foundation",
  branch: "main",
};

export function canonicalUrl(path: string) {
  return `${site.url}${path.replace(/\/?$/, "/")}`;
}

/** Repository files served next to the pages, by published name. */
export const referenceFiles = {
  "service-openapi.json": "proto/a13n-service/openapi.json",
  "harness-ui-openapi.json": "frontend/apps/a13n-harness-ui/src/openapi.json",
  "service-settings.json": "scripts/docs/service-settings.schema.json",
} as const;

export function sourceUrl(path: string) {
  return `${site.repository}/blob/${site.branch}/${path}`;
}

/** Published URL of a page's Markdown source, for readers and LLM tools. */
export function markdownSegments(slugs: string[]) {
  const segments = slugs.length === 0 ? ["index"] : [...slugs];
  segments.push(`${segments.pop()}.md`);
  return segments;
}

export function markdownUrl(slugs: string[]) {
  return `${basePath}/md/${markdownSegments(slugs).join("/")}`;
}

export function absoluteDocLink(
  href: string,
  isPage: (path: string) => boolean,
) {
  const path = href.split(/[?#]/, 1)[0];
  const suffix = href.slice(path.length);
  const absolute = path === site.url || path.startsWith(`${site.url}/`);
  if (!absolute && (!path.startsWith("/") || path.startsWith("//")))
    return href;

  const local = absolute ? path.slice(origin.length) : path;
  const prefixed = local === basePath || local.startsWith(`${basePath}/`);
  const docsPath = (prefixed ? local.slice(basePath.length) : local) || "/";
  if (isPage(docsPath.replace(/\/$/, "") || "/"))
    return `${canonicalUrl(docsPath)}${suffix}`;
  if (prefixed) return `${origin}${local}${suffix}`;
  if (
    docsPath.startsWith("/reference/") &&
    Object.hasOwn(referenceFiles, docsPath.slice("/reference/".length))
  )
    return `${site.url}${docsPath}${suffix}`;
  return `${origin}${local}${suffix}`;
}

/** Replace only link destinations, leaving code and Markdown formatting intact. */
export function rewriteMarkdownLinks(
  markdown: string,
  rewrite: (href: string) => string,
) {
  const edits: { start: number; end: number; text: string }[] = [];
  function destination(this: CompileContext, token: Token) {
    // Keep mdast's destination handling while capturing the exact source range.
    const href = this.resume();
    const node = this.stack.at(-1);
    if (
      node?.type !== "link" &&
      node?.type !== "definition" &&
      node?.type !== "image"
    )
      return;
    node.url = href;
    if (node.type === "image") return;
    const url = rewrite(href);
    if (url !== href) {
      edits.push({
        start: token.start.offset,
        end: token.end.offset,
        text: url.replaceAll(/[&\\()<>]/g, "\\$&").replaceAll(" ", "%20"),
      });
    }
  }
  fromMarkdown(markdown, {
    mdastExtensions: [
      {
        exit: {
          resourceDestinationString: destination,
          definitionDestinationString: destination,
        },
      },
    ],
  });
  for (const { start, end, text } of edits.reverse()) {
    markdown = `${markdown.slice(0, start)}${text}${markdown.slice(end)}`;
  }
  return markdown;
}
