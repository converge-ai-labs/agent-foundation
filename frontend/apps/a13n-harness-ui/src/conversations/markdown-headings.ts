import { headingAnchor } from "../shell/page-links";

type HeadingNode = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HeadingNode[];
};

function headingText(node: HeadingNode): string {
  if (node.type === "text") return node.value ?? "";
  return node.children?.map(headingText).join("") ?? "";
}

export function markdownHeadings({ localAnchorsOnly = false } = {}) {
  return (tree: HeadingNode) => {
    const used = new Set<string>();
    const nextSuffix = new Map<string, number>();
    const anchors: Record<string, unknown>[] = [];
    const visit = (node: HeadingNode) => {
      if (/^h[1-6]$/.test(node.tagName ?? "")) {
        const base = headingText(node)
          .toLowerCase()
          .replace(/[^\p{L}\p{N}\p{M}\s_-]/gu, "")
          .trim()
          .replace(/\s/g, "-");
        if (/[^_-]/.test(base)) {
          let slug = base;
          let suffix = nextSuffix.get(base) ?? 1;
          while (used.has(slug)) slug = `${base}-${suffix++}`;
          nextSuffix.set(base, suffix);
          used.add(slug);
          (node.properties ??= {}).dataHeadingSlug = slug;
        }
      }
      if (localAnchorsOnly && node.tagName === "a" && node.properties)
        anchors.push(node.properties);
      node.children?.forEach(visit);
    };
    visit(tree);
    for (const properties of anchors) {
      const href = properties.href;
      if (typeof href === "string" && href.startsWith("#")) {
        const anchor = headingAnchor(href);
        if (!anchor || !used.has(anchor.toLowerCase())) delete properties.href;
      }
    }
  };
}

export function scrollToMarkdownHeading(
  root: Element,
  anchor: string,
): boolean {
  const target = anchor.toLowerCase();
  const heading = Array.from(root.querySelectorAll("[data-heading-slug]")).find(
    (element) => element.getAttribute("data-heading-slug") === target,
  );
  if (!heading?.scrollIntoView) return false;
  heading.scrollIntoView({ block: "start" });
  return true;
}
