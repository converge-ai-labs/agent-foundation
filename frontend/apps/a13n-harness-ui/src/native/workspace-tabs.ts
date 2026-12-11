import { selectedLocalDirectory } from "../configuration/environment-selection";
import type { AppTabTarget } from "../app-plugins/contract";
import type { BackgroundTarget } from "../conversations/background-work";
import type { DiffSelection } from "./changes";
import { withinRoot } from "./buffer";

export type FileListPosition = {
  directory: string;
  path: string;
  expandedPaths?: string[];
  filter?: string;
  hideIgnored?: boolean;
  rowOffset?: number;
};

export type TabContent =
  | ({ kind: "app"; title?: string } & AppTabTarget)
  | { kind: "background"; target: BackgroundTarget }
  | { kind: "new" }
  | {
      kind: "files";
      directory: string;
      root: string;
      position?: FileListPosition;
    }
  | { kind: "file"; path: string; root: string; position?: FileListPosition }
  | {
      kind: "changes";
      root: string;
      selection: DiffSelection | null;
      lastSelection?: DiffSelection | null;
      choices: DiffSelection[];
    }
  | { kind: "work-notes" }
  | { kind: "browser" }
  | { kind: "terminal" };

export type WorkspaceTab = TabContent & { id: string };
export type WorkspaceTabs = { items: WorkspaceTab[]; active: string };
export type TabAction =
  | { type: "open"; tab: WorkspaceTab; replace: boolean }
  | { type: "select"; id: string }
  | { type: "update"; id: string; content: TabContent }
  | { type: "set-title"; id: string; title: string }
  | { type: "navigate"; content: TabContent }
  | { type: "close"; id: string; emptyId: string }
  | { type: "restore"; state: WorkspaceTabs };

export function emptyTabs(id: string): WorkspaceTabs {
  return { items: [{ id, kind: "new" }], active: id };
}

export function defaultLocalWorkspace(
  roots: readonly string[],
  defaultEnvironment?: string | null,
  reserved?: Iterable<string>,
) {
  return (
    selectedLocalDirectory(roots, defaultEnvironment, reserved) ??
    roots[0] ??
    ""
  );
}

export function terminalDirectory(
  roots: readonly string[],
  browsedRoot: string,
  defaultRoot: string,
) {
  return roots.includes(browsedRoot) ? browsedRoot : defaultRoot;
}

export function reanchorWorkspaceTabs(
  state: WorkspaceTabs,
  previous: readonly string[],
  roots: readonly string[],
  fallbackRoot = defaultLocalWorkspace(roots),
): WorkspaceTabs {
  const items = state.items.map((tab): WorkspaceTab => {
    // Explicit linked worktrees can live outside the directory selection.
    if (!("root" in tab) || !previous.includes(tab.root)) return tab;
    if (tab.kind === "changes") {
      return roots.includes(tab.root)
        ? tab
        : {
            id: tab.id,
            kind: "changes",
            root: fallbackRoot,
            selection: null,
            choices: [],
          };
    }
    if (tab.kind !== "file" && tab.kind !== "files") return tab;
    const target = tab.kind === "file" ? tab.path : tab.directory;
    if (roots.includes(tab.root) && withinRoot(target, tab.root)) return tab;
    const root = roots.find((folder) => withinRoot(target, folder));
    if (root) return { ...tab, root, position: undefined };
    return {
      id: tab.id,
      kind: "files",
      root: fallbackRoot,
      directory: fallbackRoot,
    };
  });
  return items.every((tab, index) => tab === state.items[index])
    ? state
    : { ...state, items };
}

function sameTarget(a: WorkspaceTab, b: WorkspaceTab) {
  if (a.kind !== b.kind) return false;
  switch (a.kind) {
    case "app":
      return (
        b.kind === "app" &&
        a.appId === b.appId &&
        a.tabId === b.tabId &&
        a.instanceKey === b.instanceKey
      );
    case "background":
      return (
        b.kind === "background" &&
        a.target.kind === b.target.kind &&
        a.target.id === b.target.id &&
        a.target.threadId === b.target.threadId
      );
    case "file":
      return b.kind === "file" && a.path === b.path;
    case "files":
      return b.kind === "files" && a.directory === b.directory;
    case "changes":
      return b.kind === "changes" && a.root === b.root;
    case "work-notes":
    case "browser":
    case "terminal":
      return true;
    default:
      return false;
  }
}

export function workspaceTabs(
  state: WorkspaceTabs,
  action: TabAction,
): WorkspaceTabs {
  switch (action.type) {
    case "restore":
      return action.state;
    case "select":
      return state.items.some((tab) => tab.id === action.id)
        ? { ...state, active: action.id }
        : state;
    case "set-title": {
      const title = action.title.trim().slice(0, 160) || undefined;
      const tab = state.items.find(({ id }) => id === action.id);
      if (tab?.kind !== "app" || tab.title === title) return state;
      return {
        ...state,
        items: state.items.map((item) =>
          item === tab ? { ...tab, title } : item,
        ),
      };
    }
    case "navigate":
    case "update": {
      const id = action.type === "navigate" ? state.active : action.id;
      return {
        ...state,
        items: state.items.map((tab) =>
          tab.id === id ? { ...action.content, id: tab.id } : tab,
        ),
      };
    }
    case "open": {
      const existing = state.items.find((tab) => sameTarget(tab, action.tab));
      if (
        existing?.kind === "background" &&
        action.tab.kind === "background" &&
        (action.tab.target.kind === "tasks" ||
          action.tab.target.kind === "notes" ||
          action.tab.target.kind === "worktrees" ||
          action.tab.target.kind === "links")
      ) {
        return {
          items: state.items.map((tab) =>
            tab.id === existing.id ? { ...action.tab, id: existing.id } : tab,
          ),
          active: existing.id,
        };
      }
      if (existing?.kind === "app" && action.tab.kind === "app") {
        const next = { ...action.tab, id: existing.id, title: existing.title };
        return {
          items: state.items.map((tab) =>
            tab.id === existing.id ? next : tab,
          ),
          active: existing.id,
        };
      }
      if (
        existing &&
        (action.tab.kind === "background" ||
          action.tab.kind === "browser" ||
          action.tab.kind === "terminal" ||
          action.tab.kind === "work-notes")
      )
        return { ...state, active: existing.id };
      const id =
        existing?.id ?? (action.replace ? state.active : action.tab.id);
      const next = { ...action.tab, id };
      let items = state.items;
      if (existing) {
        items = items.map((tab) => (tab.id === id ? next : tab));
        if (action.replace && state.active !== id)
          items = items.filter((tab) => tab.id !== state.active);
      } else if (action.replace) {
        items = items.map((tab) => (tab.id === state.active ? next : tab));
      } else items = [...items, next];
      return { items, active: id };
    }
    case "close": {
      const index = state.items.findIndex((tab) => tab.id === action.id);
      if (index === -1) return state;
      const items = state.items.filter((tab) => tab.id !== action.id);
      if (!items.length) return emptyTabs(action.emptyId);
      return {
        items,
        active:
          state.active === action.id
            ? items[Math.min(index, items.length - 1)]!.id
            : state.active,
      };
    }
  }
}

const appTabId = /^[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$/;
export function readAppTab(search: string): AppTabTarget | undefined {
  const raw = new URLSearchParams(search).get("appTab");
  if (!raw || raw.length > 8192) return;
  try {
    const target = JSON.parse(raw) as AppTabTarget;
    if (
      typeof target.appId !== "string" ||
      target.appId.length > 64 ||
      !appTabId.test(target.appId) ||
      typeof target.tabId !== "string" ||
      target.tabId.length > 64 ||
      !appTabId.test(target.tabId)
    )
      return;
    if (
      target.instanceKey !== undefined &&
      (typeof target.instanceKey !== "string" ||
        target.instanceKey.length > 128)
    )
      return;
    if (
      target.params !== undefined &&
      (!target.params ||
        typeof target.params !== "object" ||
        Array.isArray(target.params))
    )
      return;
    return {
      appId: target.appId,
      tabId: target.tabId,
      instanceKey: target.instanceKey,
      params: target.params,
    };
  } catch {
    return;
  }
}
export function appTabSearch(search: string, target?: AppTabTarget): string {
  const params = new URLSearchParams(search);
  // Switching App tabs replaces the supporting pane's previous deep link.
  if (target || params.has("appTab")) {
    for (const key of [
      "native",
      "native_path",
      "line",
      "diff_path",
      "comparison",
      "terminal",
    ])
      params.delete(key);
  }
  if (target)
    params.set(
      "appTab",
      JSON.stringify({
        appId: target.appId,
        tabId: target.tabId,
        instanceKey: target.instanceKey,
        params: target.params,
      }),
    );
  else params.delete("appTab");
  const query = params.toString();
  return query ? `?${query}` : "";
}
