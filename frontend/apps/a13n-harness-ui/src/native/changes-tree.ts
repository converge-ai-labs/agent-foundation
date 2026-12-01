export type ChangeViewMode = "tree" | "list";

export type ChangePathEntry = {
  path: string;
  original_path?: string | null;
};

export type ChangeTreeDirectoryNode<T extends ChangePathEntry> = {
  kind: "directory";
  /** Full repository-relative directory path (deepest segment when compacted). */
  path: string;
  /** Displayed directory label (joins compacted single-child chains with "/"). */
  label: string;
  children: ChangeTreeNode<T>[];
};

export type ChangeTreeFileNode<T extends ChangePathEntry> = {
  kind: "file";
  /** Full repository-relative entry path (verbatim from Git). */
  path: string;
  /** Basename displayed at the leaf (retains trailing "/" for summarized dirs). */
  name: string;
  /** Original basename when renamed within the same directory. */
  sameDirectoryFrom: string | null;
  /** Full original path when moved across directories. */
  movedFrom: string | null;
  entry: T;
};

export type ChangeTreeNode<T extends ChangePathEntry> =
  ChangeTreeDirectoryNode<T> | ChangeTreeFileNode<T>;

type BuilderDir<T extends ChangePathEntry> = {
  name: string;
  path: string;
  dirs: Map<string, BuilderDir<T>>;
  files: ChangeTreeFileNode<T>[];
};

function compareNames(a: string, b: string) {
  return (
    a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }) ||
    (a < b ? -1 : a > b ? 1 : 0)
  );
}

export function splitGitPath(raw: string) {
  const trailingSlash = raw.endsWith("/");
  const clean = trailingSlash ? raw.replace(/\/+$/, "") : raw;
  const segments = clean ? clean.split("/") : [raw];
  const base = segments.pop() ?? raw;
  return {
    dirSegments: segments,
    dir: segments.join("/"),
    name: trailingSlash ? `${base}/` : base,
  };
}

function finalizeChildren<T extends ChangePathEntry>(
  dir: BuilderDir<T>,
): ChangeTreeNode<T>[] {
  const directories: ChangeTreeDirectoryNode<T>[] = [...dir.dirs.values()]
    .sort((a, b) => compareNames(a.name, b.name))
    .map((child) => {
      let current = child;
      let label = child.name;
      while (current.dirs.size === 1 && current.files.length === 0) {
        const [only] = current.dirs.values();
        if (!only) break;
        label = `${label}/${only.name}`;
        current = only;
      }
      return {
        kind: "directory",
        path: current.path,
        label,
        children: finalizeChildren(current),
      };
    });
  const files = [...dir.files].sort(
    (a, b) =>
      compareNames(a.name, b.name) ||
      (a.path < b.path ? -1 : a.path > b.path ? 1 : 0),
  );
  return [...directories, ...files];
}

export function buildChangeTree<T extends ChangePathEntry>(
  entries: readonly T[],
): ChangeTreeNode<T>[] {
  const root: BuilderDir<T> = {
    name: "",
    path: "",
    dirs: new Map(),
    files: [],
  };
  for (const entry of entries) {
    const current = splitGitPath(entry.path);
    const origin = entry.original_path
      ? splitGitPath(entry.original_path)
      : null;
    let folder = root;
    for (const segment of current.dirSegments) {
      let next = folder.dirs.get(segment);
      if (!next) {
        next = {
          name: segment,
          path: folder.path ? `${folder.path}/${segment}` : segment,
          dirs: new Map(),
          files: [],
        };
        folder.dirs.set(segment, next);
      }
      folder = next;
    }
    folder.files.push({
      kind: "file",
      path: entry.path,
      name: current.name,
      sameDirectoryFrom:
        origin && origin.dir === current.dir ? origin.name : null,
      movedFrom:
        origin && origin.dir !== current.dir
          ? (entry.original_path ?? null)
          : null,
      entry,
    });
  }
  return finalizeChildren(root);
}

export function flattenChangeTree<T extends ChangePathEntry>(
  nodes: readonly ChangeTreeNode<T>[],
): T[] {
  const result: T[] = [];
  const visit = (items: readonly ChangeTreeNode<T>[]) => {
    for (const node of items) {
      if (node.kind === "directory") visit(node.children);
      else result.push(node.entry);
    }
  };
  visit(nodes);
  return result;
}

export function ancestorDirectoryPaths(path: string): string[] {
  const { dirSegments } = splitGitPath(path);
  const ancestors: string[] = [];
  let current = "";
  for (const segment of dirSegments) {
    current = current ? `${current}/${segment}` : segment;
    ancestors.push(current);
  }
  return ancestors;
}
