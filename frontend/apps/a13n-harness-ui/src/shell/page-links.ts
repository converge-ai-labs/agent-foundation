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

export function isWorkbenchPath(path: string): boolean {
  return (
    validAppPath(path) &&
    (path === "/" ||
      /^\/(?:new|bot|(?:threads|drafts)\/[^/]+|schedules\/[^/]+\/runs\/[^/]+)$/.test(
        path,
      ))
  );
}

const appPagePattern = /^\/apps\/[^/]+\/[^/]+(?:\/.*)?$/;
const settingsPattern = /^\/settings(?:\/.*)?$/;
const withoutTrailingSlash = (path: string) => path.replace(/([^/])\/$/, "$1");

function isFileWorkbenchPath(path: string): boolean {
  const normalized = withoutTrailingSlash(path);
  return (
    isWorkbenchPath(normalized) ||
    (appPagePattern.test(normalized) && validAppPath(normalized))
  );
}

export function sameWorkbench(target: URL, current: URL): boolean {
  if (
    withoutTrailingSlash(target.pathname) !==
    withoutTrailingSlash(current.pathname)
  )
    return false;
  return (
    !["/", "/new"].includes(withoutTrailingSlash(target.pathname)) ||
    !target.searchParams.has("project") ||
    target.searchParams.get("project") === current.searchParams.get("project")
  );
}

function validAppPath(path: string): boolean {
  if (path === "/") return true;
  return (
    path.startsWith("/") &&
    path
      .slice(1)
      .split("/")
      .every((segment) => {
        try {
          const decoded = decodeURIComponent(segment);
          return (
            !!decoded &&
            decoded !== "." &&
            decoded !== ".." &&
            !/[/\\\0]/.test(decoded)
          );
        } catch {
          return false;
        }
      })
  );
}

function sameInstanceUrl(href: string, currentHref: string): URL | null {
  if (!href || href.startsWith("#")) return null;
  // Check before URL parsing, which normalizes dot segments and backslashes.
  const rawPath = href
    .split(/[?#]/, 1)[0]!
    .replace(/^(?:https?:)?\/\/[^/\\]*/i, "");
  if (
    /[\\\x00-\x1f]/.test(rawPath) ||
    /[\0\t\r\n]/.test(href) ||
    /(?:^|\/)(?:\.|%2e){1,2}(?:\/|$)/i.test(rawPath)
  )
    return null;
  try {
    const current = new URL(currentHref);
    const target = new URL(href, current);
    return /^https?:$/.test(target.protocol) &&
      target.origin === current.origin &&
      !target.username &&
      !target.password
      ? target
      : null;
  } catch {
    return null;
  }
}

export function sameInstanceAppLink(
  href: string,
  currentHref: string,
): URL | null {
  if (href.includes("#")) return null;
  const target = sameInstanceUrl(href, currentHref);
  if (!target) return null;
  const path = withoutTrailingSlash(target.pathname);
  if (!validAppPath(path)) return null;
  // Keep this route boundary aligned with Workbench's owner routes.
  return isWorkbenchPath(path) ||
    /^\/(?:memory|inbox|usage|archived|setup|drafts|projects|schedules)$/.test(
      path,
    ) ||
    /^\/(?:projects|schedules)\/[^/]+$/.test(path) ||
    settingsPattern.test(path) ||
    appPagePattern.test(path)
    ? target
    : null;
}

const isAbsoluteHostPath = (path: string) =>
  !path.includes("\0") && /^(?:\/|[A-Za-z]:\\|\\\\)/.test(path);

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
  project?: string | null,
): string | null {
  const file = parseLocalFile(href);
  if (!file) return null;
  return hostFileLink(file.path, currentPath, file.line, project);
}

function hostFileLink(
  path: string,
  currentPath: string,
  line?: number,
  project?: string | null,
) {
  const base = isFileWorkbenchPath(currentPath) ? currentPath : "/";
  const projectQuery =
    project != null && ["/", "/new"].includes(withoutTrailingSlash(currentPath))
      ? `&project=${encodeURIComponent(project)}`
      : "";
  return `${base}?native=files&native_path=${encodeURIComponent(path)}${line === undefined ? "" : `&line=${line}`}${projectQuery}`;
}

export function isRelativeFileDestination(href: string): boolean {
  return !!href && !/^(?:[\\/?#]|[a-z][a-z\d+.-]*:)/i.test(href);
}

export function relativeFileLink(
  href: string,
  currentPath: string,
  basePath: string,
  project?: string | null,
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
      project,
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
  const target = sameInstanceUrl(href, currentHref);
  if (!target || !isFileWorkbenchPath(target.pathname)) return null;
  const { pane, path, line, anchor } = nativeLink(target.search, target.hash);
  return pane === "files" && isAbsoluteHostPath(path)
    ? { path, line, ...(anchor === undefined ? {} : { anchor }) }
    : null;
}

export type HostChangesLink = {
  path: string;
  diffPath?: string;
  comparison?: NonNullable<ReturnType<typeof nativeLink>["comparison"]>;
};

export function linkedHostChanges(
  href: string,
  currentHref: string,
): HostChangesLink | null {
  if (href.includes("#")) return null;
  const target = sameInstanceUrl(href, currentHref);
  if (!target || !isWorkbenchPath(target.pathname)) return null;
  const { pane, path, diffPath, comparison } = nativeLink(target.search);
  return pane === "changes" &&
    isAbsoluteHostPath(path) &&
    !diffPath.includes("\0")
    ? { path, ...(diffPath && comparison ? { diffPath, comparison } : {}) }
    : null;
}

export type WorkbenchPanelLink = Pick<
  ReturnType<typeof nativeLink>,
  "background" | "terminal"
>;

export function linkedWorkbenchPanel(
  href: string,
  currentHref: string,
): WorkbenchPanelLink | null {
  const target = sameInstanceAppLink(href, currentHref);
  if (
    !target ||
    !isWorkbenchPath(target.pathname) ||
    !sameWorkbench(target, new URL(currentHref))
  )
    return null;
  const { background, terminal } = nativeLink(target.search);
  return (background || terminal) && !terminal.includes("\0")
    ? { background, terminal }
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
