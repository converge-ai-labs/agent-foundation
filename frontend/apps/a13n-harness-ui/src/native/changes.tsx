import { useTranslation } from "../i18n";
import type { TFunction } from "i18next";
import {
  Fragment,
  memo,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  Button,
  FileTypeIcon,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuCheckboxItem,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  Popover,
  PopoverTrigger,
  PopoverPopup,
} from "a13n-ui";
import {
  CaretDown,
  CaretRight,
  Folder,
  GitBranch,
  DotsThree,
  ArrowLeft,
  ArrowRight,
} from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import { useStatus, useTransport } from "../transport/context";
import { ErrorNotice, SearchField } from "../shell/ui";
import { DebugOnly } from "../shell/debug";
import { readPreference, writePreference } from "../shell/preferences";
import { PatchEditor } from "./patch-editor";
import { gitPath } from "./buffer";
import {
  ancestorDirectoryPaths,
  buildChangeTree,
  flattenChangeTree,
  splitGitPath,
  type ChangePathEntry,
  type ChangeTreeFileNode,
  type ChangeTreeNode,
  type ChangeViewMode,
} from "./changes-tree";
import styles from "./native.module.css";

type Page = { offset: number; expected_revision?: string };
export function gitChangeLabel(change: Schema<"GitChange">, t: TFunction) {
  if (change.kind === "conflicted") return t("Conflict");
  if (change.kind === "untracked") return t("New", { context: "git" });
  if (change.kind === "ignored") return t("Ignored");
  const labels: Record<string, string> = {
    M: t("Modified"),
    A: t("Added"),
    D: t("Deleted"),
    R: t("Renamed"),
    C: t("Copied"),
    T: t("Type changed"),
  };
  return (
    [
      ...new Set(
        [change.index_status, change.worktree_status]
          .map((status) => labels[status])
          .filter(Boolean),
      ),
    ].join(" - ") || t("Changed")
  );
}
export function useGitStatus(
  path: string,
  includeIgnored: boolean,
  refetchOnMount: boolean | "always" = "always",
) {
  const { client } = useTransport();
  const feature = useStatus().data?.features?.host_git;
  const discovery = useQuery({
    queryKey: ["native", "repository", path],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/host/git/repository", {
          params: { query: { path } },
          signal,
        }),
      ),
    enabled: !!path && !!feature,
    refetchOnMount,
  });
  const root = discovery.data?.repository?.root;
  const status = useInfiniteQuery({
    queryKey: ["native", "git-status", root, includeIgnored],
    initialPageParam: { offset: 0 } as Page,
    queryFn: ({ pageParam, signal }) =>
      result(
        client.GET("/api/host/git/status", {
          params: {
            query: {
              path: root!,
              include_ignored: includeIgnored,
              ...pageParam,
            },
          },
          signal,
        }),
      ),
    getNextPageParam: (last): Page | undefined =>
      last.next_offset === null
        ? undefined
        : { offset: last.next_offset, expected_revision: last.revision },
    enabled: !!root && discovery.data?.state === "repository" && !!feature,
    refetchOnMount,
  });
  const entries = useMemo(
    () => status.data?.pages.flatMap((page) => page.entries) ?? [],
    [status.data],
  );
  return { discovery, status, feature, entries };
}
export function changeAxes(
  change: Schema<"GitChange">,
): Schema<"GitDiff">["comparison"][] {
  if (change.kind === "ignored") return [];
  if (change.kind === "untracked") return ["untracked"];
  const axes: Schema<"GitDiff">["comparison"][] = [];
  if (change.index_status !== "." && change.index_status !== " ")
    axes.push("staged");
  if (change.worktree_status !== "." && change.worktree_status !== " ")
    axes.push("unstaged");
  return axes;
}
export type DiffSelection = {
  repository_path: string;
  path: string;
  comparison: Schema<"GitDiff">["comparison"];
};
type ChangeEntry = Schema<"GitChange"> | Schema<"GitBranchChange">;

function changeRowTitle(entry: ChangePathEntry) {
  return entry.original_path
    ? `${entry.original_path} → ${entry.path}`
    : entry.path;
}

function entryStatusText(
  entry: ChangeEntry,
  axis: Schema<"GitDiff">["comparison"],
  t: TFunction,
) {
  const status =
    "status" in entry
      ? entry.status
      : entry.kind === "conflicted"
        ? t("Conflict")
        : axis === "staged"
          ? entry.index_status
          : axis === "unstaged"
            ? entry.worktree_status
            : t("New", { context: "git" });
  const submodule =
    "submodule" in entry && entry.submodule && entry.submodule !== "N..."
      ? ` - ${entry.submodule}`
      : "";
  return `${status}${submodule}`;
}

function ChangeEntryIcon({ path }: { path: string }) {
  return path.endsWith("/") ? (
    <Folder size={16} aria-hidden className={styles.changeFolderIcon} />
  ) : (
    <FileTypeIcon name={path} kind="file" />
  );
}

function CompactDirectoryLabel({ label }: { label: string }) {
  const segments = label.split("/");
  return (
    <>
      {segments.map((segment, index) => (
        <Fragment key={`${index}-${segment}`}>
          {index > 0 && (
            <>
              /<wbr />
            </>
          )}
          {segment}
        </Fragment>
      ))}
    </>
  );
}

function ChangeTreeList<T extends ChangePathEntry>({
  scope,
  nodes,
  collapsed,
  onToggle,
  renderFile,
}: {
  scope: string;
  nodes: readonly ChangeTreeNode<T>[];
  collapsed: ReadonlySet<string>;
  onToggle: (key: string) => void;
  renderFile: (node: ChangeTreeFileNode<T>) => ReactNode;
}) {
  return (
    <>
      {nodes.map((node) => {
        if (node.kind === "file") return renderFile(node);
        const key = `${scope}:${node.path}`;
        const expanded = !collapsed.has(key);
        return (
          <Fragment key={key}>
            <button
              type="button"
              className={styles.changeDirRow}
              aria-expanded={expanded}
              title={node.path}
              onClick={() => onToggle(key)}
            >
              <FileTypeIcon name={node.label} kind="directory" />
              <span>
                <CompactDirectoryLabel label={node.label} />
              </span>
            </button>
            {expanded && (
              <div
                className={styles.directoryChildren}
                role="group"
                aria-label={node.label}
              >
                <ChangeTreeList
                  scope={scope}
                  nodes={node.children}
                  collapsed={collapsed}
                  onToggle={onToggle}
                  renderFile={renderFile}
                />
              </div>
            )}
          </Fragment>
        );
      })}
    </>
  );
}

const changeViewListeners = new Set<(mode: ChangeViewMode) => void>();

function readChangeView(): ChangeViewMode {
  return readPreference("changes-view", "tree") === "list" ? "list" : "tree";
}

function publishChangeView(mode: ChangeViewMode) {
  writePreference("changes-view", mode);
  for (const listener of changeViewListeners) listener(mode);
}

function selectionKey(selection: DiffSelection) {
  return `${selection.repository_path}:${selection.comparison}:${selection.path}`;
}

function scrollSelectedRow(row: HTMLButtonElement | null) {
  row?.scrollIntoView?.({ block: "nearest" });
}

export const Changes = memo(function Changes({
  path,
  openFile,
  selected,
  highlighted,
  select,
  onChoices,
  variant = "panel",
  returnRequest = 0,
  scrollSelectionIntoView = variant === "picker",
}: {
  path: string;
  openFile: (path: string) => void;
  selected: DiffSelection | null;
  highlighted?: DiffSelection | null;
  select: (selection: DiffSelection | null, choices?: DiffSelection[]) => void;
  onChoices?: (choices: DiffSelection[]) => void;
  variant?: "panel" | "picker";
  returnRequest?: number;
  scrollSelectionIntoView?: boolean;
}) {
  const activeSelection = selected ?? highlighted ?? null;
  const { t } = useTranslation();
  const queries = useQueryClient();
  const container = useRef<HTMLDivElement>(null);
  const lastRowOffset = useRef<{ key: string; offset: number } | null>(null);
  const handledReturn = useRef(returnRequest);
  const [ignored, setIgnored] = useState(false);
  const [filter, setFilter] = useState("");
  const [view, setView] = useState<ChangeViewMode>(readChangeView);
  useEffect(() => {
    changeViewListeners.add(setView);
    return () => {
      changeViewListeners.delete(setView);
    };
  }, []);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [groupOpenOverrides, setGroupOpenOverrides] = useState<
    Record<string, boolean>
  >({});
  const [filterCollapsed, setFilterCollapsed] = useState<Set<string>>(
    () => new Set(),
  );
  const filterActive = filter.trim().length > 0;
  const activeCollapsed = filterActive ? filterCollapsed : collapsed;
  const changeView = (next: ChangeViewMode) => {
    publishChangeView(next);
  };
  const toggleFiltered = (key: string) => {
    setFilterCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };
  const toggleDirectory = (key: string) => {
    if (filterActive) {
      toggleFiltered(key);
      return;
    }
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };
  const { discovery, status, feature, entries } = useGitStatus(
    path,
    ignored,
    variant === "picker" ? false : "always",
  );
  const firstPage = status.data?.pages[0];
  const repository = firstPage?.repository ?? discovery.data?.repository;
  const baseRef = firstPage?.base_ref;
  const branchEntries = firstPage?.branch_entries;
  const branchError = firstPage?.branch_error;
  const { rawGroups, ignoredMatches } = useMemo(() => {
    const query = filter.toLowerCase();
    const matchesPath = (entry: ChangePathEntry) =>
      `${entry.path} ${entry.original_path ?? ""}`
        .toLowerCase()
        .includes(query);
    const matches = entries.filter(matchesPath);
    const workingAxes = ["staged", "unstaged", "untracked"] as const;
    return {
      rawGroups: [
        ...workingAxes.map((axis) => ({
          axis,
          rows: matches.filter((entry) => changeAxes(entry).includes(axis)),
        })),
        {
          axis: "branch" as const,
          rows: (branchEntries ?? []).filter(matchesPath),
        },
      ].filter(({ rows }) => rows.length),
      ignoredMatches: ignored
        ? matches.filter((entry) => entry.kind === "ignored")
        : [],
    };
  }, [entries, branchEntries, filter, ignored]);
  const groups = useMemo(
    () =>
      rawGroups.map((group) => {
        const tree = buildChangeTree<ChangeEntry>(group.rows);
        return {
          ...group,
          tree,
          orderedRows: view === "tree" ? flattenChangeTree(tree) : group.rows,
        };
      }),
    [rawGroups, view],
  );
  const ignoredTree = useMemo(
    () => (view === "tree" ? buildChangeTree(ignoredMatches) : []),
    [ignoredMatches, view],
  );
  const root = repository?.root;
  const choices = useMemo(
    () =>
      root
        ? groups.flatMap(({ axis, orderedRows }) =>
            orderedRows.map(({ path }) => ({
              repository_path: root,
              path,
              comparison: axis,
            })),
          )
        : [],
    [groups, root],
  );
  useEffect(() => {
    onChoices?.(choices);
  }, [choices, onChoices]);
  const selectedRepo = activeSelection?.repository_path;
  const selectedPath = activeSelection?.path;
  const selectedComparison = activeSelection?.comparison;
  useEffect(() => {
    if (!root || !selectedPath || !selectedComparison || selectedRepo !== root)
      return;
    const group = `${root}:${selectedComparison}`;
    const directories = ancestorDirectoryPaths(selectedPath).map(
      (dir) => `${group}:${dir}`,
    );
    const reveal = (previous: Set<string>, keys: string[]) => {
      if (!keys.some((key) => previous.has(key))) return previous;
      const next = new Set(previous);
      for (const key of keys) next.delete(key);
      return next;
    };
    setCollapsed((previous) => reveal(previous, directories));
    setFilterCollapsed((previous) =>
      reveal(previous, [`group:${group}`, ...directories]),
    );
    setGroupOpenOverrides((previous) =>
      previous[group] === false ? { ...previous, [group]: true } : previous,
    );
  }, [root, selectedComparison, selectedPath, selectedRepo]);
  useLayoutEffect(() => {
    if (handledReturn.current === returnRequest) return;
    handledReturn.current = returnRequest;
    if (
      variant !== "panel" ||
      !activeSelection ||
      !root ||
      activeSelection.repository_path !== root
    )
      return;
    const button = container.current?.querySelector<HTMLButtonElement>(
      '[data-selected-change="true"]',
    );
    if (!button) return;
    const body = button.closest<HTMLElement>("[data-pane]");
    if (!body || body.hidden || button.closest("[inert]")) return;
    const key = selectionKey(activeSelection);
    if (lastRowOffset.current?.key === key) {
      body.scrollTop +=
        button.getBoundingClientRect().top -
        body.getBoundingClientRect().top -
        lastRowOffset.current.offset;
    }
    button.scrollIntoView?.({ block: "nearest" });
    button.focus({ preventScroll: true });
    if (button.classList.contains(styles.returnedFile!)) {
      button.classList.remove(styles.returnedFile!);
      void button.offsetWidth;
    }
    button.classList.add(styles.returnedFile!);
  }, [returnRequest, variant, root, activeSelection]);
  if (!feature)
    return (
      <div className={styles.empty}>
        <h3>{t("Git unavailable")}</h3>
        <p>
          {t(
            "Install Git on the server and turn on computer sharing to view changes.",
          )}
        </p>
      </div>
    );
  if (!path)
    return <p>{t("Choose a server directory to inspect its repository.")}</p>;
  const labels = {
    staged: { name: t("Staged"), title: t("HEAD → index") },
    unstaged: { name: t("Unstaged"), title: t("Index → worktree") },
    untracked: { name: t("Untracked"), title: t("New files") },
    branch: {
      name: baseRef
        ? t("Committed · {{base}}", { base: baseRef })
        : t("Committed"),
      title: baseRef
        ? t("{{base}} → HEAD", { base: baseRef })
        : t("Branch → HEAD"),
    },
  };
  const selectChange = (
    next: DiffSelection,
    button: HTMLButtonElement | null,
  ) => {
    const body = button?.closest<HTMLElement>("[data-pane]");
    if (button && body) {
      lastRowOffset.current = {
        key: selectionKey(next),
        offset:
          button.getBoundingClientRect().top - body.getBoundingClientRect().top,
      };
    }
    select(next, choices);
  };
  const hasWorkingGroups = groups.some(({ axis }) => axis !== "branch");
  const isGroupOpen = (
    axis: Schema<"GitDiff">["comparison"],
    count: number,
  ) => {
    const key = `${root ?? path}:${axis}`;
    if (filterActive) return !filterCollapsed.has(`group:${key}`);
    if (key in groupOpenOverrides) return groupOpenOverrides[key]!;
    if (
      activeSelection &&
      activeSelection.repository_path === root &&
      activeSelection.comparison === axis
    )
      return true;
    return !(axis === "branch" && hasWorkingGroups && count > 50);
  };
  const toggleGroup = (
    axis: Schema<"GitDiff">["comparison"],
    open: boolean,
  ) => {
    const key = `${root ?? path}:${axis}`;
    if (filterActive) {
      toggleFiltered(`group:${key}`);
      return;
    }
    setGroupOpenOverrides((previous) =>
      previous[key] === open ? previous : { ...previous, [key]: open },
    );
  };
  return (
    <div
      ref={container}
      className={`${styles.changes} ${variant === "picker" ? styles.changesPicker : ""}`}
    >
      <ErrorNotice
        errors={[discovery.error, status.error]}
        retry={() => {
          void queries.resetQueries({ queryKey: ["native", "git-status"] });
          void discovery.refetch();
        }}
      />
      {(discovery.isFetching || status.isFetching) && (
        <small role="status">{t("Refreshing Git status…")}</small>
      )}
      {discovery.data?.state !== "repository" && discovery.data && (
        <div className={styles.empty}>
          <h3>
            {discovery.data.state === "bare"
              ? t("Bare repository")
              : t("No Git worktree here")}
          </h3>
          <p>
            {t(
              "Choose a Git worktree folder. Other files are still available in Files.",
            )}
          </p>
        </div>
      )}
      {repository && (
        <>
          {variant !== "picker" && (
            <details className={styles.repo}>
              <summary
                aria-label={t("Repository details")}
                title={repository.root}
              >
                <GitBranch size={14} aria-hidden />
                <span>
                  {repository.branch ?? t("Detached HEAD")}
                  {!repository.head_oid ? t(" - No commits yet") : ""}
                </span>
                <CaretRight size={12} aria-hidden />
              </summary>
              <div>
                <p>{t("Worktree: {{path}}", { path: repository.root })}</p>
                {baseRef && <p>{t("Base: {{base}}", { base: baseRef })}</p>}
                <DebugOnly>
                  <p>
                    {t("HEAD: {{head}}", {
                      head: repository.head_oid ?? t("Empty tree (no commits)"),
                    })}
                  </p>
                  <p>
                    {t("Git directory: {{path}}", { path: repository.git_dir })}
                  </p>
                  <p>
                    {t("Common directory: {{path}}", {
                      path: repository.common_dir,
                    })}
                  </p>
                </DebugOnly>
                <p>{t("Changes include all work in this checkout.")}</p>
              </div>
            </details>
          )}
          <div className={styles.directoryToolbar}>
            <SearchField
              label={t("Filter loaded changes by path")}
              placeholder={t("Filter changes…")}
              value={filter}
              onChange={(value) => {
                setFilter(value);
                setFilterCollapsed(new Set());
              }}
            />
            <Menu>
              <MenuTrigger
                render={
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t("Change filters")}
                    title={t("Change filters")}
                  />
                }
              >
                <DotsThree />
              </MenuTrigger>
              <MenuPopup align="end">
                <MenuRadioGroup
                  value={view}
                  onValueChange={(value) => {
                    if (value === "tree" || value === "list") changeView(value);
                  }}
                  aria-label={t("Display as")}
                >
                  <MenuRadioItem value="tree" closeOnClick>
                    {t("Tree view")}
                  </MenuRadioItem>
                  <MenuRadioItem value="list" closeOnClick>
                    {t("List view")}
                  </MenuRadioItem>
                </MenuRadioGroup>
                <MenuSeparator />
                <MenuCheckboxItem
                  checked={ignored}
                  onCheckedChange={setIgnored}
                >
                  {t("Show ignored entries")}
                </MenuCheckboxItem>
              </MenuPopup>
            </Menu>
          </div>
          {status.hasNextPage && (
            <small>
              {t("Counts and filtering cover loaded changes only.")}
            </small>
          )}
          {groups.map(({ axis, rows, tree }) => {
            const groupOpen = isGroupOpen(axis, rows.length);
            return (
              <details
                className={styles.changeGroup}
                key={axis}
                open={groupOpen}
              >
                <summary
                  title={labels[axis].title}
                  onClick={(event) => {
                    event.preventDefault();
                    toggleGroup(axis, !groupOpen);
                  }}
                >
                  <CaretRight size={12} aria-hidden />
                  <span>{labels[axis].name}</span>
                  <small>
                    {rows.length}
                    {axis !== "branch" && status.hasNextPage ? "+" : ""}
                  </small>
                </summary>
                {groupOpen &&
                  (view === "tree" ? (
                    <ChangeTreeList
                      scope={`${repository.root}:${axis}`}
                      nodes={tree}
                      collapsed={activeCollapsed}
                      onToggle={toggleDirectory}
                      renderFile={(node) => {
                        const entry = node.entry;
                        const isSelected =
                          activeSelection?.path === entry.path &&
                          activeSelection.comparison === axis &&
                          activeSelection.repository_path === repository.root;
                        return (
                          <button
                            type="button"
                            className={`${styles.changeRow} ${isSelected ? styles.selected : ""}`}
                            data-selected-change={isSelected || undefined}
                            ref={
                              isSelected && scrollSelectionIntoView
                                ? scrollSelectedRow
                                : undefined
                            }
                            key={entry.path}
                            title={changeRowTitle(entry)}
                            onClick={(event) =>
                              selectChange(
                                {
                                  repository_path: repository.root,
                                  path: entry.path,
                                  comparison: axis,
                                },
                                event.currentTarget,
                              )
                            }
                          >
                            <ChangeEntryIcon path={entry.path} />
                            <span className={styles.changeLabel}>
                              <span className={styles.changeName}>
                                {node.sameDirectoryFrom
                                  ? `${node.sameDirectoryFrom} → `
                                  : ""}
                                {node.name}
                              </span>
                              {node.movedFrom && (
                                <span className={styles.changeOrigin}>
                                  {`← ${node.movedFrom}`}
                                </span>
                              )}
                            </span>
                            <small>{entryStatusText(entry, axis, t)}</small>
                          </button>
                        );
                      }}
                    />
                  ) : (
                    rows.map((entry) => {
                      const isSelected =
                        activeSelection?.path === entry.path &&
                        activeSelection.comparison === axis &&
                        activeSelection.repository_path === repository.root;
                      return (
                        <button
                          type="button"
                          className={`${styles.changeRow} ${isSelected ? styles.selected : ""}`}
                          data-selected-change={isSelected || undefined}
                          ref={
                            isSelected && scrollSelectionIntoView
                              ? scrollSelectedRow
                              : undefined
                          }
                          key={entry.path}
                          title={changeRowTitle(entry)}
                          onClick={(event) =>
                            selectChange(
                              {
                                repository_path: repository.root,
                                path: entry.path,
                                comparison: axis,
                              },
                              event.currentTarget,
                            )
                          }
                        >
                          <ChangeEntryIcon path={entry.path} />
                          <span>
                            {entry.original_path
                              ? `${entry.original_path} → `
                              : ""}
                            {entry.path}
                          </span>
                          <small>{entryStatusText(entry, axis, t)}</small>
                        </button>
                      );
                    })
                  ))}
              </details>
            );
          })}
          {branchError && (
            <ErrorNotice
              inline
              error={branchError}
              message={t("Couldn't load committed changes: {{message}}", {
                message: branchError,
              })}
            />
          )}
          {view === "tree" ? (
            <ChangeTreeList
              scope={`${repository.root}:ignored`}
              nodes={ignoredTree}
              collapsed={activeCollapsed}
              onToggle={toggleDirectory}
              renderFile={(node) => (
                <button
                  type="button"
                  className={styles.changeRow}
                  key={node.entry.path}
                  title={node.entry.path}
                  onClick={() =>
                    openFile(gitPath(repository.root, node.entry.path))
                  }
                >
                  <ChangeEntryIcon path={node.entry.path} />
                  <span className={styles.changeLabel}>
                    <span className={styles.changeName}>{node.name}</span>
                  </span>
                  <small>{t("Open in Files")}</small>
                </button>
              )}
            />
          ) : (
            ignoredMatches.map((entry) => (
              <button
                type="button"
                className={styles.changeRow}
                key={entry.path}
                title={entry.path}
                onClick={() => openFile(gitPath(repository.root, entry.path))}
              >
                <ChangeEntryIcon path={entry.path} />
                <span>{entry.path}</span>
                <small>{t("Open in Files")}</small>
              </button>
            ))
          )}
          {!groups.length &&
            !ignoredMatches.length &&
            !branchError &&
            status.isSuccess &&
            !status.error && (
              <p className={styles.changeEmpty}>
                {filter
                  ? t("No loaded changes match this filter.")
                  : status.hasNextPage
                    ? t("No changes in this loaded page.")
                    : t("No changes in this worktree.")}
              </p>
            )}
          {status.hasNextPage && (
            <Button
              variant="ghost"
              size="sm"
              disabled={status.isFetching}
              onClick={() => void status.fetchNextPage()}
            >
              {t("Load more changes")}
            </Button>
          )}
        </>
      )}
    </div>
  );
});

function DiffFileIdentity({ path }: { path: string }) {
  const { dir, name } = splitGitPath(path);
  return (
    <>
      <ChangeEntryIcon path={path} />
      <span className={styles.diffPath}>
        <bdi className={styles.diffPathName}>{name}</bdi>
        {dir && (
          <span className={styles.diffPathDirectory} dir="rtl">
            <bdi>{dir}</bdi>
          </span>
        )}
      </span>
    </>
  );
}

export function DiffView({
  selection,
  threadId,
  openFile,
  choices = [],
  navigate,
  showFilePicker = true,
}: {
  selection: DiffSelection;
  threadId?: string;
  openFile: (path: string, line?: number) => void;
  choices?: DiffSelection[];
  navigate?: (selection: DiffSelection) => void;
  showFilePicker?: boolean;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [pickerOpen, setPickerOpen] = useState(false);
  const diff = useQuery({
    queryKey: ["native", "diff", selection],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/host/git/diff", {
          params: { query: selection },
          signal,
        }),
      ),
    refetchOnMount: "always",
  });
  const value = diff.data;
  const index = choices.findIndex(
    (item) =>
      item.repository_path === selection.repository_path &&
      item.path === selection.path &&
      item.comparison === selection.comparison,
  );
  const canPick = !!navigate && choices.length > 0 && showFilePicker;
  useEffect(() => {
    if (!canPick) setPickerOpen(false);
  }, [canPick]);
  return (
    <section className={styles.file} aria-label={t("Reviewed Git diff")}>
      <div className={styles.diffHeader}>
        {canPick ? (
          <div className={styles.diffPickerSlot}>
            <Popover open={pickerOpen} onOpenChange={setPickerOpen}>
              <PopoverTrigger
                render={
                  <Button
                    variant="ghost"
                    size="sm"
                    className={styles.diffPickerTrigger}
                    aria-label={t("Switch changed file")}
                    title={selection.path}
                  />
                }
              >
                <DiffFileIdentity path={selection.path} />
                <CaretDown size={12} aria-hidden />
              </PopoverTrigger>
              <PopoverPopup align="start" className={styles.changePickerPopup}>
                {pickerOpen && (
                  <div className={`${styles.changePickerBody} a13n-scrollbar`}>
                    <Changes
                      variant="picker"
                      path={selection.repository_path}
                      selected={selection}
                      select={(next) => {
                        if (!next) return;
                        navigate(next);
                        setPickerOpen(false);
                      }}
                      openFile={(target) => {
                        setPickerOpen(false);
                        openFile(target);
                      }}
                    />
                  </div>
                )}
              </PopoverPopup>
            </Popover>
          </div>
        ) : (
          <div className={styles.diffFileLabel} title={selection.path}>
            <DiffFileIdentity path={selection.path} />
          </div>
        )}
        <div className={styles.diffHeaderActions}>
          {navigate && choices.length > 1 && (
            <nav
              className={styles.changeNavigation}
              aria-label={t("Review changed files")}
            >
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Previous file")}
                title={t("Previous file")}
                disabled={index <= 0}
                onClick={() => navigate(choices[index - 1]!)}
              >
                <ArrowLeft />
              </Button>
              <span>
                {index >= 0 ? `${index + 1} / ${choices.length}` : "—"}
              </span>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Next file")}
                title={t("Next file")}
                disabled={index < 0 || index >= choices.length - 1}
                onClick={() => navigate(choices[index + 1]!)}
              >
                <ArrowRight />
              </Button>
            </nav>
          )}
          <Button
            variant="ghost"
            size="sm"
            onClick={() =>
              openFile(gitPath(selection.repository_path, selection.path))
            }
          >
            {t("Open in Files")}
          </Button>
        </div>
      </div>
      <ErrorNotice error={diff.error} retry={() => void diff.refetch()} />
      {diff.isFetching && <p role="status">{t("Reading comparison…")}</p>}
      {value && (
        <>
          {value.original_path && (
            <p>
              {t("Rename: {{from}} → {{to}}", {
                from: value.original_path,
                to: value.path,
              })}
            </p>
          )}
          {value.presentation === "text" && value.text != null ? (
            <PatchEditor
              key={value.revision}
              value={value}
              threadId={threadId}
              disabled={diff.isFetching || !!diff.error}
              openLine={
                selection.comparison === "unstaged" ||
                selection.comparison === "untracked"
                  ? (line) =>
                      openFile(
                        gitPath(selection.repository_path, selection.path),
                        line,
                      )
                  : undefined
              }
            />
          ) : (
            <p>
              {value.presentation === "binary"
                ? t(
                    "This isn't UTF-8 text. Open it in Files to attach the file instead.",
                  )
                : t("No changes on this comparison axis.")}
            </p>
          )}
          <DebugOnly>
            <details className={styles.metadata}>
              <summary>{t("Comparison version")}</summary>
              <p>
                {t("Repository: {{path}}", { path: value.repository.root })}
              </p>
              <p>
                {t("HEAD: {{head}}", {
                  head:
                    value.repository.head_oid ?? t("Empty tree (unborn HEAD)"),
                })}
              </p>
              <p>
                {t("Index: {{revision}}", { revision: value.index_revision })}
              </p>
              <p>
                {t("Diff revision: {{revision}}", { revision: value.revision })}
              </p>
              <p>
                {t("Git directory: {{path}}", {
                  path: value.repository.git_dir,
                })}
              </p>
            </details>
          </DebugOnly>
        </>
      )}
    </section>
  );
}
