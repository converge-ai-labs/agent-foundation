import {
  linkedHostFile,
  localFileLink,
  parseLocalFile,
} from "../shell/page-links";

type DestinationNode = { url?: string; children?: DestinationNode[] };

// Markdown-to-HTML conversion escapes stray percent signs in destinations.
// Reject invalid file URIs before that would turn them into valid file names.
export function rejectInvalidFileLinks() {
  return function visit(node: DestinationNode) {
    if (node.url && /^file:/i.test(node.url) && !parseLocalFile(node.url))
      node.url = "";
    node.children?.forEach(visit);
  };
}

type MediaNode = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: MediaNode[];
};

export function localFileLinks({ currentPath }: { currentPath: string }) {
  return (tree: MediaNode) => {
    const visit = (node: MediaNode) => {
      const key =
        node.tagName === "a" ? "href" : node.tagName === "img" ? "src" : null;
      if (key && node.properties) {
        const value = node.properties[key];
        if (typeof value === "string") {
          const link = localFileLink(value, currentPath);
          if (link) node.properties[key] = link;
        }
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

// Add block previews next to prose, never interactive controls inside anchors
// or paragraphs. Original links stay intact. Remote URLs remain ordinary links.
export function linkedMediaPreviews({ currentHref }: { currentHref: string }) {
  return (tree: MediaNode) => {
    const seen = new Set<string>();
    const collect = (
      node: MediaNode,
      paths: Set<string>,
      insideAnchor = false,
    ) => {
      if (
        !node.tagName ||
        !["a", "img", "strong", "em", "del", "span"].includes(node.tagName)
      )
        return;
      const href = node.properties?.[node.tagName === "img" ? "src" : "href"];
      const path =
        typeof href === "string"
          ? linkedHostFile(href, currentHref)?.path
          : undefined;
      // Resolve MIME lazily near the viewport, including extensionless links.
      // Unknown files keep their original workbench link, not an inline embed.
      if (path) {
        if (!seen.has(path) && seen.size < 8) {
          seen.add(path);
          paths.add(path);
        }
        if (node.tagName === "img") {
          const name = String(
            node.properties?.alt || path.split(/[\\/]/).at(-1),
          );
          node.tagName = insideAnchor ? "span" : "a";
          node.properties = insideAnchor ? {} : { href };
          node.children = [{ type: "text", value: name }];
        }
      }
      node.children?.forEach((child) =>
        collect(child, paths, insideAnchor || node.tagName === "a"),
      );
    };
    const previews = (paths: Set<string>): MediaNode[] =>
      [...paths].map((path) => ({
        type: "element",
        tagName: "figure",
        properties: { dataHostMediaPath: path },
        children: [],
      }));
    const visit = (parent: MediaNode) => {
      if (!parent.children) return;
      const next: MediaNode[] = [];
      for (const child of parent.children) {
        const paths = new Set<string>();
        if (child.tagName === "p" || /^h[1-6]$/.test(child.tagName ?? "")) {
          child.children?.forEach((inline) => collect(inline, paths));
          next.push(child, ...previews(paths));
        } else {
          if (["li", "td", "th"].includes(child.tagName ?? ""))
            child.children?.forEach((inline) => collect(inline, paths));
          visit(child);
          if (paths.size) child.children?.push(...previews(paths));
          next.push(child);
        }
      }
      parent.children = next;
    };
    visit(tree);
  };
}
