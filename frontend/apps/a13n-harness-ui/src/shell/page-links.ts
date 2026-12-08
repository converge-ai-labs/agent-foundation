import type { ActivitySection } from "../conversations/background-work";
import type { Schema } from "../transport/client";

export function pageLink(
  focus: Schema<"PageFocus">,
  sources: Schema<"ConfigurationSourceInfo">[] = [],
): string | null {
  const target = focus.target;
  const root = focus.root_thread_id
    ? `/threads/${encodeURIComponent(focus.root_thread_id)}`
    : "/";
  const query = new URLSearchParams();
  switch (target.kind) {
    case "conversation":
      return `/threads/${encodeURIComponent(target.thread_id)}`;
    case "project":
      return `/projects/${encodeURIComponent(target.project_id)}`;
    case "resource": {
      const source = sources.find(
        (item) =>
          item.resource_kind === target.resource_kind &&
          item.resource_ids.includes(target.resource_id),
      );
      return source
        ? `/settings/source?path=${encodeURIComponent(source.relative_path)}`
        : null;
    }
    case "workbench":
      return target.section === "home"
        ? "/"
        : target.section === "catalog"
          ? "/settings/agents"
          : "/settings";
    case "file":
      query.set("native", "files");
      query.set("native_path", target.path);
      break;
    case "changes":
      query.set("native", "changes");
      query.set("native_path", target.repository_root);
      if (target.path && target.comparison) {
        query.set("diff_path", target.path);
        query.set("comparison", target.comparison);
      }
      break;
    case "terminal":
      query.set("terminal", target.terminal_id);
      break;
  }
  return `${root}?${query}`;
}

const isWorkbenchPath = (path: string) =>
  path === "/" || /^\/threads\/[^/]+$/.test(path);

function lineNumber(value: string | null | undefined): number | undefined {
  if (!value || !/^\d+$/.test(value)) return;
  const line = Number(value);
  if (Number.isSafeInteger(line) && line > 0) return line;
}

export function lineAnchor(hash: string): number | undefined {
  return lineNumber(/^#L(\d+)(?:-L0*[1-9]\d*)?$/i.exec(hash)?.[1]);
}

export function headingAnchor(hash: string): string | undefined {
  if (!hash.startsWith("#") || hash.length === 1) return;
  try {
    const anchor = decodeURIComponent(hash.slice(1));
    if (!anchor.includes("\0")) return anchor;
  } catch {
    // Malformed fragments do not address a heading.
  }
}

export function parseLocalFile(
  href: string,
): { path: string; line?: number } | null {
  // Match the authority before decoding. URL's file parser accepts legacy
  // spellings and normalizes path segments before we can inspect them.
  const match =
    /^file:\/\/(?:localhost)?(\/[^\\?#]*)(?:\?[^#]*)?(#[\s\S]*)?$/i.exec(href);
  if (!match) return null;
  let path: string;
  try {
    path = decodeURIComponent(match[1]!);
  } catch {
    return null;
  }
  if (path.includes("\0") || /^\/[\\/]/.test(path)) return null;
  if (/^\/[A-Za-z]:/.test(path)) {
    if (!/^\/[A-Za-z]:\//.test(path)) return null;
    path = path.slice(1).replaceAll("/", "\\");
  }
  return { path, line: lineAnchor(match[2] ?? "") };
}

export function localFileLink(
  href: string,
  currentPath: string,
): string | null {
  const file = parseLocalFile(href);
  if (!file) return null;
  return hostFileLink(file.path, currentPath, file.line);
}

function hostFileLink(path: string, currentPath: string, line?: number) {
  const base = isWorkbenchPath(currentPath) ? currentPath : "/";
  return `${base}?native=files&native_path=${encodeURIComponent(path)}${line === undefined ? "" : `&line=${line}`}`;
}

export function isRelativeFileDestination(href: string): boolean {
  return !!href && !/^(?:[\\/?#]|[a-z][a-z\d+.-]*:)/i.test(href);
}

export function relativeFileLink(
  href: string,
  currentPath: string,
  basePath: string,
): string | null {
  if (!isRelativeFileDestination(href)) return null;
  const root = /^(?:[a-z]:[\\/]|\\\\[^\\/]+[\\/][^\\/]+[\\/]?|\/)/i.exec(
    basePath,
  )?.[0];
  if (!root) return null;
  const separator = root === "/" ? "/" : "\\";
  const segments = separator === "/" ? /\// : /[\\/]/;
  const parts = basePath.slice(root.length).split(segments).slice(0, -1);
  const resolved: string[] = [];
  const add = (part: string) => {
    if (part === "..") resolved.pop();
    else if (part && part !== ".") resolved.push(part);
  };
  parts.forEach(add);

  const hashIndex = href.indexOf("#");
  const hash = hashIndex === -1 ? "" : href.slice(hashIndex);
  const path = (hashIndex === -1 ? href : href.slice(0, hashIndex)).split(
    "?",
    1,
  )[0]!;
  try {
    for (const segment of path.split("/")) {
      const part = decodeURIComponent(segment);
      if (part.includes("\0") || part.includes("/")) return null;
      // mdast also encodes literal Windows separators as %5C.
      part.split(segments).forEach(add);
    }
    const line = lineAnchor(hash);
    const anchor = line === undefined ? headingAnchor(hash) : undefined;
    if (hash.length > 1 && line === undefined && anchor === undefined)
      return null;
    const nativeRoot = root.replaceAll("/", separator);
    const target = nativeRoot.endsWith(separator)
      ? nativeRoot
      : nativeRoot + separator;
    const link = hostFileLink(
      target + resolved.join(separator),
      currentPath,
      line,
    );
    return anchor === undefined
      ? link
      : `${link}#${encodeURIComponent(anchor)}`;
  } catch {
    return null;
  }
}

export function linkedHostFile(
  href: string,
  currentHref: string,
): { path: string; line?: number; anchor?: string } | null {
  // A document fragment is not a new Host-file destination, even when the
  // current workbench URL already has a native Files query.
  if (href.startsWith("#")) return null;
  let target: URL;
  let current: URL;
  try {
    target = new URL(href, currentHref);
    current = new URL(currentHref);
  } catch {
    return null;
  }
  if (target.origin !== current.origin || !isWorkbenchPath(target.pathname))
    return null;
  const { pane, path, line, anchor } = nativeLink(target.search, target.hash);
  return pane === "files" && /^(?:\/|[A-Za-z]:\\|\\\\)/.test(path)
    ? { path, line, ...(anchor === undefined ? {} : { anchor }) }
    : null;
}

export function nativeLink(
  search: string,
  hash = "",
): {
  pane: "files" | "changes" | null;
  path: string;
  line?: number;
  anchor?: string;
  diffPath: string;
  comparison: Schema<"GitDiff">["comparison"] | null;
  terminal: string;
  background: ActivitySection | null;
} {
  const query = new URLSearchParams(search);
  const pane = query.get("native");
  const comparison = query.get("comparison");
  const line =
    pane === "files"
      ? (lineNumber(query.get("line")) ?? lineAnchor(hash))
      : undefined;
  const anchor =
    pane === "files" && line === undefined ? headingAnchor(hash) : undefined;
  return {
    pane: pane === "files" || pane === "changes" ? pane : null,
    path: query.get("native_path") || "",
    line,
    ...(anchor === undefined ? {} : { anchor }),
    diffPath: query.get("diff_path") || "",
    comparison:
      comparison === "staged" ||
      comparison === "unstaged" ||
      comparison === "untracked" ||
      comparison === "branch"
        ? comparison
        : null,
    terminal: query.get("terminal") || "",
    background:
      pane === "subagents" ||
      pane === "tools" ||
      pane === "tasks" ||
      pane === "notes" ||
      pane === "worktrees" ||
      pane === "links"
        ? pane
        : null,
  };
}
