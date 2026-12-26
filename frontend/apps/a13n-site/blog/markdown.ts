import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { codeThemes, languageTitles } from "a13n-ui/code-theme";
import GithubSlugger from "github-slugger";
import type { Element, ElementContent, Parents, Root } from "hast";
import { toHtml } from "hast-util-to-html";
import { parseFragment, type DefaultTreeAdapterTypes } from "parse5";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import remarkRehype from "remark-rehype";
import { bundledLanguages, codeToHast } from "shiki";
import { unified } from "unified";
import { visit } from "unist-util-visit";

import { esc, messages, type Locale } from "./identity.ts";

const processor = (locale: Locale) =>
  unified()
    .use(remarkParse)
    .use(remarkGfm)
    .use(remarkRehype, {
      // Posts and their inline SVGs are reviewed repository source.
      allowDangerousHtml: true,
      footnoteLabel: messages[locale].notes,
      footnoteBackLabel: () => messages[locale].noteBack,
      footnoteLabelProperties: { className: ["notes-head"] },
    });

export interface Heading {
  id: string;
  title: string;
  depth: 2 | 3;
}

interface RenderOptions {
  locale?: Locale;
  assetPath?: string;
  canonicalHeadings?: Heading[];
}

/** A post body, its navigation headings, and its reading-time inputs. */
export async function render(
  markdown: string,
  dir: string,
  { locale = "en", assetPath, canonicalHeadings }: RenderOptions = {},
) {
  const parser = processor(locale);
  const mdast = parser.parse(markdown);
  let words = 0;
  let han = 0;
  visit(mdast, "text", ({ value }) => {
    if (locale === "zh-CN" || locale === "ja") {
      value = value.replace(
        /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/gu,
        () => {
          han++;
          return " ";
        },
      );
    }
    words += value.split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length;
  });
  const hast = (await parser.run(mdast)) as Root;
  const headings = linkHeadings(hast, locale, canonicalHeadings);
  wrapTables(hast);
  await Promise.all([highlightCode(hast, locale), placeFigures(hast, dir)]);
  if (assetPath) resolveImages(hast, assetPath);
  return {
    html: toHtml(hast, { allowDangerousHtml: true }),
    words,
    han,
    headings,
  };
}

const relativeImage = (src: string) =>
  !/^(?:[a-z][a-z\d+.-]*:|[/?#])/i.test(src);

/** Both editions serve images from the English post's asset directory. */
function resolveImages(tree: Root, assetPath: string) {
  const resolve = (src: string) =>
    relativeImage(src) ? `${assetPath}${src.replace(/^\.\//, "")}` : src;
  visit(tree, "element", (node) => {
    if (node.tagName === "img" && typeof node.properties.src === "string")
      node.properties.src = resolve(node.properties.src);
  });
  visit(tree, "raw", (node) => {
    if (!/<img\b/i.test(node.value)) return;
    // Use the parser's attribute locations; preserve the rest of the trusted HTML.
    const edits: { start: number; end: number; text: string }[] = [];
    function findImages(node: DefaultTreeAdapterTypes.Node) {
      if ("tagName" in node && node.tagName === "img") {
        const src = node.attrs.find((attr) => attr.name === "src")?.value;
        const location = node.sourceCodeLocation?.attrs?.src;
        if (src && location && relativeImage(src))
          edits.push({
            start: location.startOffset,
            end: location.endOffset,
            text: `src="${esc(resolve(src))}"${node.attrs.some(({ name }) => name === "vite-ignore") ? "" : " vite-ignore"}`,
          });
      }
      if ("childNodes" in node) node.childNodes.forEach(findImages);
    }
    findImages(parseFragment(node.value, { sourceCodeLocationInfo: true }));
    for (const { start, end, text } of edits.reverse())
      node.value = node.value.slice(0, start) + text + node.value.slice(end);
  });
}

const el = (
  tagName: string,
  properties: Element["properties"],
  children: ElementContent[] = [],
): Element => ({ type: "element", tagName, properties, children });

const text = (node: ElementContent | Root): string =>
  node.type === "text"
    ? node.value
    : "children" in node
      ? node.children.map((child) => text(child as ElementContent)).join("")
      : "";

/** Preserve table semantics while wide comparisons scroll within the page. */
function wrapTables(tree: Root) {
  visit(tree, "element", (node, index, parent) => {
    if (node.tagName !== "table" || index === undefined || !parent) return;
    parent.children[index] = el("div", { className: ["table-scroll"] }, [node]);
    return index + 1;
  });
}

/** Section headings get GitHub's IDs and a link to themselves. */
function linkHeadings(
  tree: Root,
  locale: Locale,
  canonicalHeadings?: Heading[],
) {
  const slugger = new GithubSlugger();
  const headings: Heading[] = [];
  visit(tree, "element", (node) => {
    if (!/^h[23]$/.test(node.tagName) || node.properties.id) return;
    const title = text(node);
    const id = canonicalHeadings?.[headings.length]?.id ?? slugger.slug(title);
    node.properties.id = id;
    headings.push({ id, title, depth: node.tagName === "h2" ? 2 : 3 });
    node.children.push(
      el(
        "a",
        {
          className: ["anchor"],
          href: `#${node.properties.id}`,
          ariaLabel: messages[locale].anchor,
        },
        [{ type: "text", value: "#" }],
      ),
    );
  });
  return headings;
}

/** Shiki's singleton serves both posts and the directory. The page owns the background. */
export async function highlightedPre(source: string, lang: string) {
  const highlighted = await codeToHast(source, {
    lang: lang in bundledLanguages ? lang : "text",
    theme: codeThemes.light,
  });
  const pre = highlighted.children[0] as Element;
  pre.properties.style = String(pre.properties.style ?? "").replace(
    /background-color:[^;]+;?/,
    "",
  );
  return pre;
}

/** Fenced code in the shared code palette, under a bar with its file name or language and a copy button. */
async function highlightCode(tree: Root, locale: Locale) {
  const blocks: { pre: Element; parent: Parents }[] = [];
  visit(tree, "element", (node, _index, parent) => {
    if (node.tagName === "pre" && parent) blocks.push({ pre: node, parent });
  });
  await Promise.all(
    blocks.map(async ({ pre, parent }) => {
      const code = pre.children[0] as Element;
      const lang = String(
        (code.properties.className as string[] | undefined)?.[0] ?? "",
      ).replace(/^language-/, "");
      const meta = String(code.data?.meta ?? "");
      const label = /title="([^"]+)"/.exec(meta)?.[1] ?? languageTitles[lang];
      const shiki = await highlightedPre(text(code).replace(/\n$/, ""), lang);
      const block = el("div", { className: ["codeblock"] }, [
        el("div", { className: ["cb-head"] }, [
          el("span", {}, label ? [{ type: "text", value: label }] : []),
          el("button", { className: ["cb-copy"], type: "button" }, [
            { type: "text", value: messages[locale].copy },
          ]),
        ]),
        shiki,
      ]);
      parent.children.splice(parent.children.indexOf(pre), 1, block);
    }),
  );
}

/**
 * A paragraph holding only an image becomes a figure captioned by the image's
 * title. SVG drawings are inlined so they take the page's faces and line colors.
 */
async function placeFigures(tree: Root, dir: string) {
  const figures: { paragraph: Element; image: Element; parent: Parents }[] = [];
  visit(tree, "element", (node, _index, parent) => {
    // post images are served beside the page, not bundled
    if (node.tagName === "img") node.properties["vite-ignore"] = "";
    if (node.tagName !== "p" || !parent) return;
    const content = node.children.filter(
      (child) => child.type !== "text" || child.value.trim(),
    );
    if (
      content.length === 1 &&
      content[0].type === "element" &&
      content[0].tagName === "img"
    )
      figures.push({ paragraph: node, image: content[0], parent });
  });
  await Promise.all(
    figures.map(async ({ paragraph, image, parent }) => {
      const src = String(image.properties.src);
      const caption = image.properties.title;
      delete image.properties.title;
      let body: ElementContent = image;
      if (relativeImage(src) && src.endsWith(".svg")) {
        const svg = await readFile(join(dir, src), "utf8");
        // narrow screens keep the drawing at its drawn width, so labels stay legible
        const width = /viewBox="[\d.-]+ [\d.-]+ ([\d.]+)/.exec(svg)?.[1];
        body = el(
          "div",
          {
            className: ["fig-scroll"],
            role: "img",
            ariaLabel: String(image.properties.alt ?? ""),
            style: width ? `--w: ${width}px` : undefined,
          },
          [{ type: "raw", value: svg.replace(/^<\?xml[^>]*>\s*/, "") }],
        );
      }
      const children: ElementContent[] = [body];
      if (caption) {
        const [, label, rest] =
          /^((?:(?:Figure|Figura|Abbildung|그림)\s+|[图図]\s*)\d+\.)?\s*(.*)$/s.exec(
            String(caption),
          )!;
        children.push(
          el("figcaption", {}, [
            ...(label ? [el("b", {}, [{ type: "text", value: label }])] : []),
            { type: "text", value: label ? ` ${rest}` : rest },
          ]),
        );
      }
      parent.children.splice(
        parent.children.indexOf(paragraph),
        1,
        el("figure", { className: ["fig"] }, children),
      );
    }),
  );
}
