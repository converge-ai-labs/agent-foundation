import { expect, it } from "vitest";
import {
  appTabSearch,
  readAppTab,
  emptyTabs,
  defaultLocalWorkspace,
  reanchorWorkspaceTabs,
  terminalDirectory,
  workspaceTabs,
  type WorkspaceTab,
} from "./workspace-tabs";

const file: WorkspaceTab = {
  id: "first",
  kind: "file",
  path: "/first.txt",
  root: "/",
};
const second: WorkspaceTab = {
  id: "second",
  kind: "file",
  path: "/second.txt",
  root: "/",
};

it("replaces a new tab with its selected content and keeps other file tabs", () => {
  let state = workspaceTabs(emptyTabs("new"), {
    type: "open",
    tab: file,
    replace: true,
  });
  expect(state.items).toEqual([{ ...file, id: "new" }]);
  state = workspaceTabs(state, { type: "open", tab: second, replace: false });
  expect(state.items.map((tab) => tab.kind)).toEqual(["file", "file"]);
  expect(state.active).toBe("second");
});

it("selects an already open file and removes only the replaced picker", () => {
  const state = {
    items: [file, second, { id: "new", kind: "new" } as const],
    active: "new",
  };
  const selected = workspaceTabs(state, {
    type: "open",
    tab: { ...file, id: "unused" },
    replace: true,
  });
  expect(selected.items).toEqual([file, second]);
  expect(selected.active).toBe(file.id);
});

it.each([
  ["browser", true],
  ["terminal", false],
] as const)(
  "reuses the sole %s tab and retains the initiating new tab with replace=%s",
  (kind, replace) => {
    const tab: WorkspaceTab = { id: "existing", kind };
    const state = {
      items: [tab, { id: "new", kind: "new" } as const],
      active: "new",
    };
    const next = workspaceTabs(state, {
      type: "open",
      tab: { id: "unused", kind },
      replace,
    });
    expect(next.active).toBe(tab.id);
    expect(next.items).toBe(state.items);
    expect(next.items.filter((item) => item.kind === kind)).toHaveLength(1);
  },
);

it("applies an App title without restoring the parameters captured by an older render", () => {
  const tab: WorkspaceTab = {
    id: "app",
    kind: "app",
    appId: "fixture",
    tabId: "panel",
    params: { line: 1 },
  };
  const updated = workspaceTabs(
    { items: [tab, file], active: tab.id },
    {
      type: "open",
      tab: { ...tab, id: "unused", params: { line: 2 } },
      replace: false,
    },
  );
  const action = {
    type: "set-title",
    id: tab.id,
    title: "  Renamed  ",
  } as const;
  const renamed = workspaceTabs(updated, action);
  expect(renamed.items).toEqual([
    { ...tab, params: { line: 2 }, title: "Renamed" },
    file,
  ]);
  expect(renamed.active).toBe(tab.id);
  expect(workspaceTabs(renamed, action)).toBe(renamed);
});

it("closing an inactive tab leaves the current tab selected; closing the active one selects its neighbor", () => {
  const state = {
    items: [file, second, { id: "browser", kind: "browser" } as const],
    active: "second",
  };
  const inactive = workspaceTabs(state, {
    type: "close",
    id: "first",
    emptyId: "new",
  });
  expect(inactive.active).toBe("second");
  const active = workspaceTabs(state, {
    type: "close",
    id: "second",
    emptyId: "new",
  });
  expect(active.active).toBe("browser");
});

it("closing the last tab leaves a usable new tab", () => {
  expect(
    workspaceTabs(
      { items: [file], active: file.id },
      { type: "close", id: file.id, emptyId: "new" },
    ),
  ).toEqual(emptyTabs("new"));
});

it("retains a Changes selection and restores a Project's tab state", () => {
  const selection = {
    repository_path: "/",
    path: "first.txt",
    comparison: "staged" as const,
  };
  const content = {
    kind: "changes" as const,
    root: "/",
    selection,
    choices: [selection],
  };
  const state = workspaceTabs(emptyTabs("changes"), {
    type: "update",
    id: "changes",
    content,
  });
  expect(state.items[0]).toEqual({ ...content, id: "changes" });
  expect(workspaceTabs(emptyTabs("other"), { type: "restore", state })).toBe(
    state,
  );
});

it("round-trips App tab links and updates one instance without reopening its siblings", () => {
  const singleton = {
    appId: "fixture-2",
    tabId: "editor-2",
    params: { line: 1 },
  };
  const open = (
    state: ReturnType<typeof emptyTabs>,
    id: string,
    target = singleton,
  ) =>
    workspaceTabs(state, {
      type: "open",
      tab: { kind: "app", id, ...target },
      replace: false,
    });
  const keyed = (key: string) => ({ ...singleton, instanceKey: key });
  let tabs = open(emptyTabs("new"), "one", singleton);
  tabs = open(tabs, "second", keyed("two"));
  tabs = open(tabs, "third", keyed("three"));
  tabs = workspaceTabs(tabs, {
    type: "set-title",
    id: "one",
    title: "Updated title",
  });
  const updated = { ...singleton, params: { line: 9 } };
  const query = appTabSearch(
    "?project=project-one&native=changes&native_path=%2Fwork&diff_path=note.txt&comparison=staged",
    updated,
  );
  expect(readAppTab(query)).toEqual(updated);
  expect(appTabSearch(query)).toBe("?project=project-one");
  expect(
    appTabSearch(`${query}&native=files&native_path=%2Fnote.txt&line=9`),
  ).toBe("?project=project-one");
  expect(readAppTab(appTabSearch(query, keyed("three")))).toEqual(
    keyed("three"),
  );
  expect(readAppTab("?appTab=broken")).toBeUndefined();
  tabs = open(tabs, "discarded", updated);
  expect(tabs.active).toBe("one");
  expect(tabs.items.find(({ id }) => id === "one")).toEqual({
    id: "one",
    kind: "app",
    title: "Updated title",
    ...updated,
  });
  expect(tabs.items.filter(({ kind }) => kind === "app")).toHaveLength(3);
});

it("reanchors removed secondary roots without resetting valid tabs or linked worktrees", () => {
  const current: WorkspaceTab = {
    id: "secondary",
    kind: "changes",
    root: "/docs",
    selection: null,
    choices: [],
  };
  const primary: WorkspaceTab = {
    id: "primary",
    kind: "file",
    path: "/code/README.md",
    root: "/code",
  };
  const worktree: WorkspaceTab = {
    id: "linked",
    kind: "changes",
    root: "/linked-worktree",
    selection: null,
    choices: [],
  };
  const original = { items: [current, primary, worktree], active: current.id };
  const result = reanchorWorkspaceTabs(original, ["/code", "/docs"], ["/code"]);
  expect(result.active).toBe(current.id);
  expect(result.items[0]).toEqual({ ...current, root: "/code" });
  expect(result.items[1]).toBe(primary);
  expect(result.items[2]).toBe(worktree);
});

it("opens a new terminal in the browsed local root, falling back to the local default", () => {
  const roots = ["/first", "/default", "/browsing"];
  expect(terminalDirectory(roots, "/browsing", "/default")).toBe("/browsing");
  expect(terminalDirectory(roots, "/removed", "/default")).toBe("/default");
  expect(terminalDirectory([], "/removed", "")).toBe("");
});

it("selects the same Workbench directory for readable and legacy local aliases", () => {
  const roots = ["/projects/client-app", "/projects/infra"];
  expect(defaultLocalWorkspace(roots, "infra")).toBe(roots[1]);
  expect(defaultLocalWorkspace(roots, "workspace-2")).toBe(roots[1]);
  expect(defaultLocalWorkspace(roots, "workspace")).toBe(roots[0]);
  expect(defaultLocalWorkspace(roots, "remote")).toBe(roots[0]);
});
