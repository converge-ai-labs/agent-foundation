import {
  isRelativeFileDestination,
  linkedHostFile,
  localFileLink,
  parseLocalFile,
  relativeFileLink,
} from "../shell/page-links";

type DestinationNode = { url?: string; children?: DestinationNode[] };

// Markdown-to-HTML conversion escapes stray percent signs in destinations.
// Reject invalid destinations before that would turn them into valid file names.
export function rejectInvalidFileLinks({ basePath }: { basePath?: string }) {
  return function visit(node: DestinationNode) {
    const url = node.url;
    if (
      url &&
      (/^file:/i.test(url)
        ? !parseLocalFile(url)
        : basePath &&
          isRelativeFileDestination(url) &&
          !relativeFileLink(url, "/", basePath))
    )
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

export function localFileLinks({
  currentPath,
  project,
  basePath,
}: {
  currentPath: string;
  project?: string | null;
  basePath?: string;
}) {
  return (tree: MediaNode) => {
    const visit = (node: MediaNode) => {
      const key =
        node.tagName === "a" ? "href" : node.tagName === "img" ? "src" : null;
      if (key && node.properties) {
        const value = node.properties[key];
        if (typeof value === "string") {
          const link =
            localFileLink(value, currentPath, project) ??
            (basePath
              ? relativeFileLink(value, currentPath, basePath, project)
              : null);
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
    // Links may never resolve to media; reserve capacity for explicit images.
    let linkCount = 0;
    let imageCount = 0;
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
      const isImage = node.tagName === "img";
      const href = node.properties?.[isImage ? "src" : "href"];
      const path =
        typeof href === "string"
          ? linkedHostFile(href, currentHref)?.path
          : undefined;
      // Resolve MIME lazily near the viewport, including extensionless links.
      // Unknown files keep their original workbench link, not an inline embed.
      if (path) {
        if (!seen.has(path) && (isImage ? imageCount : linkCount) < 8) {
          seen.add(path);
          paths.add(path);
          if (isImage) imageCount++;
          else linkCount++;
        }
        if (isImage) {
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
