import { useTranslation } from "../i18n";
import type { TFunction } from "i18next";
import {
  Fragment,
  memo,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useId,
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
  ArrowDown,
  ArrowUp,
  ArrowSquareOut,
  CaretDoubleDown,
  CaretDoubleUp,
} from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import { useStatus, useTransport } from "../transport/context";
import { ErrorNotice, SearchField } from "../shell/ui";
import { DebugOnly } from "../shell/debug";
import { readPreference, writePreference } from "../shell/preferences";
import { PatchEditor } from "./patch-editor";
import { DiffCaptureAction } from "./capture";
import { patchLines } from "./patch";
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
  return JSON.stringify([
    selection.repository_path,
    selection.comparison,
    selection.path,
  ]);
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
        error={discovery.error || status.error}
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

const noDiffChoices: DiffSelection[] = [];
const diffWindowSize = 32;
const diffWindowStep = 12;
const diffWindowMargin = 480;

function diffWindowStart(index: number) {
  return Math.max(0, index - 8);
}

export function DiffView({
  selection,
  threadId,
  openFile,
  choices = noDiffChoices,
  navigate,
  onVisibleChange,
  navigationRequest,
  showFilePicker = true,
  visible = true,
}: {
  selection: DiffSelection;
  threadId?: string;
  openFile: (path: string, line?: number) => void;
  choices?: DiffSelection[];
  navigate?: (selection: DiffSelection) => void;
  onVisibleChange?: (selection: DiffSelection) => void;
  navigationRequest?: number;
  showFilePicker?: boolean;
  visible?: boolean;
}) {
  const { t } = useTranslation();
  const id = useId();
  const scroll = useRef<HTMLDivElement>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [nearViewport, setNearViewport] = useState<Set<string>>(
    () => new Set(),
  );
  const bodyHeights = useMemo(() => new Map<string, number>(), []);
  const keys = useMemo(() => choices.map(selectionKey), [choices]);
  const selectedKey = selectionKey(selection);
  const choiceIndex = keys.indexOf(selectedKey);
  const index = choiceIndex < 0 ? keys.length : choiceIndex;
  // A deep link or picker can select a file outside the main Changes filter.
  const extra = choiceIndex < 0 ? selection : null;
  const entries = useMemo(
    () => (extra ? [...choices, extra] : choices),
    [choices, extra],
  );
  const entryKeys = useMemo(
    () => (extra ? [...keys, selectionKey(extra)] : keys),
    [keys, extra],
  );
  const [windowStart, setWindowStart] = useState(() => diffWindowStart(index));
  const windowEnd = Math.min(entries.length, windowStart + diffWindowSize);
  const pendingAnchor = useRef<{ key: string; offset: number }>(undefined);
  const wasVisible = useRef(false);
  const lastEntryKeys = useRef(entryKeys);
  const request = navigationRequest ?? selectedKey;
  const handledNavigation = useRef<{
    request: typeof request;
    selection: string;
    awaitingChoices: boolean;
  }>(undefined);
  const programmaticTop = useRef<number>(undefined);
  const lastScrollTop = useRef(0);
  const canPick = !!navigate && showFilePicker;
  const allCollapsed = entryKeys.every((key) => collapsed.has(key));

  useEffect(() => {
    if (!canPick || !visible) setPickerOpen(false);
  }, [canPick, visible]);

  useLayoutEffect(() => {
    const root = scroll.current;
    const becameVisible = visible && !wasVisible.current;
    wasVisible.current = visible;
    if (!visible || !root) return;
    const targetInWindow = index >= windowStart && index < windowEnd;
    if (lastEntryKeys.current !== entryKeys && !targetInWindow)
      handledNavigation.current = undefined;
    lastEntryKeys.current = entryKeys;
    const previous = handledNavigation.current;
    const choicesArrived = previous?.awaitingChoices && choices.length > 0;
    const navigateToFile =
      previous?.request !== request ||
      (choicesArrived && previous.selection === selectedKey);
    const align = (element: Element, offset = 0) => {
      const targetTop =
        root.scrollTop +
        element.getBoundingClientRect().top -
        root.getBoundingClientRect().top -
        offset;
      root.scrollTop = targetTop;
      // The resulting scroll event may report a subpixel-adjusted position.
      programmaticTop.current = lastScrollTop.current = root.scrollTop;
      return targetTop - root.scrollTop;
    };
    if (navigateToFile) {
      pendingAnchor.current = undefined;
      const atEdge =
        (windowStart > 0 && index - windowStart < 3) ||
        (windowEnd < entries.length && windowEnd - index <= 4);
      const centered = diffWindowStart(index);
      if ((!targetInWindow || atEdge) && windowStart !== centered) {
        setWindowStart(centered);
        return;
      }
      const target = root.children[index - windowStart];
      if (!target) return;
      handledNavigation.current = {
        request,
        selection: selectedKey,
        awaitingChoices: choices.length === 0,
      };
      setCollapsed((previous) => {
        if (!previous.has(selectedKey)) return previous;
        const next = new Set(previous);
        next.delete(selectedKey);
        return next;
      });
      align(target);
    } else {
      // Window shifts and bulk toggles change the active card's position.
      const anchor = becameVisible
        ? { key: selectedKey, offset: 0 }
        : pendingAnchor.current;
      pendingAnchor.current = undefined;
      if (!anchor) return;
      const position = entryKeys.indexOf(anchor.key);
      const card = root.children[position - windowStart];
      if (!card) return;
      const remaining = align(card, anchor.offset);
      if (anchor.offset === 0 && remaining > 1 && windowEnd < entries.length) {
        // Short cards near the window boundary can leave too little room to
        // align. Bring more of the stream into the window and retry.
        const nextStart = Math.min(
          windowStart + diffWindowStep,
          entries.length - diffWindowSize,
          position,
        );
        if (nextStart > windowStart) {
          pendingAnchor.current = anchor;
          setWindowStart(nextStart);
        }
      }
    }
  }, [
    choices.length,
    collapsed,
    entries.length,
    entryKeys,
    index,
    request,
    selectedKey,
    visible,
    windowEnd,
    windowStart,
  ]);

  useEffect(() => {
    const root = scroll.current;
    if (!visible || !root || typeof IntersectionObserver === "undefined")
      return;
    const observer = new IntersectionObserver(
      (observations) => {
        setNearViewport((previous) => {
          const next = new Set(previous);
          for (const observation of observations) {
            const key = (observation.target as HTMLElement).dataset.diffKey;
            if (!key) continue;
            if (observation.isIntersecting && observation.intersectionRatio > 0)
              next.add(key);
            else next.delete(key);
          }
          return next.size === previous.size &&
            [...next].every((key) => previous.has(key))
            ? previous
            : next;
        });
      },
      // Do not expand placeholders above a freshly aligned file. Files below
      // get a head start; earlier files are requested once they enter view.
      { root, rootMargin: "0px 0px 600px 0px", threshold: 0.001 },
    );
    for (let position = windowStart; position < windowEnd; position++) {
      const card = root.children[position - windowStart];
      if (card) observer.observe(card);
    }
    return () => observer.disconnect();
  }, [entryKeys, visible, windowEnd, windowStart]);

  useLayoutEffect(() => {
    // Keep intersection state bounded to mounted cards. Measurements survive
    // window shifts so returning to an unloaded card preserves its space.
    const mounted = new Set(entryKeys.slice(windowStart, windowEnd));
    setNearViewport((previous) =>
      [...previous].every((key) => mounted.has(key))
        ? previous
        : new Set([...previous].filter((key) => mounted.has(key))),
    );
  }, [entryKeys, windowEnd, windowStart]);

  const syncScroll = () => {
    const root = scroll.current;
    if (!visible || !root?.children.length) return;
    const scrollTop = root.scrollTop;
    const direction = scrollTop - lastScrollTop.current;
    const expected = programmaticTop.current;
    programmaticTop.current = undefined;
    lastScrollTop.current = scrollTop;
    if (expected !== undefined && Math.abs(scrollTop - expected) <= 1) return;
    if (handledNavigation.current)
      handledNavigation.current.awaitingChoices = false;
    const top = root.getBoundingClientRect().top;
    // Find the last card whose start has passed the reading edge. The card
    // supplies the coordinates, since its header may be sticky.
    let low = 0;
    let high = root.children.length;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (root.children[middle]!.getBoundingClientRect().top <= top + 1)
        low = middle + 1;
      else high = middle;
    }
    const relative = Math.max(0, low - 1);
    const next = windowStart + relative;
    let nextStart = windowStart;
    if (direction < 0 && windowStart > 0 && scrollTop < diffWindowMargin) {
      // Prepend without dropping the active card from the bounded window.
      nextStart = Math.max(
        0,
        windowStart - diffWindowStep,
        next - diffWindowSize + 1,
      );
    } else if (
      direction > 0 &&
      windowEnd < entries.length &&
      scrollTop + root.clientHeight >= root.scrollHeight - diffWindowMargin
    ) {
      // Append without dropping the active card from the bounded window.
      nextStart = Math.min(
        windowStart + diffWindowStep,
        entries.length - diffWindowSize,
        next,
      );
    }
    if (nextStart !== windowStart) {
      pendingAnchor.current = {
        key: entryKeys[next]!,
        offset: root.children[relative]!.getBoundingClientRect().top - top,
      };
      setWindowStart(nextStart);
    }
    if (next !== index) onVisibleChange?.(entries[next]!);
  };

  return (
    <section className={styles.diffStream} aria-label={t("Reviewed Git diff")}>
      {(canPick || entries.length > 1) && (
        <div className={styles.diffToolbar}>
          {canPick && (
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
                <PopoverPopup
                  align="start"
                  className={styles.changePickerPopup}
                >
                  {pickerOpen && (
                    <div
                      className={`${styles.changePickerBody} a13n-scrollbar`}
                    >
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
          )}
          {entries.length > 1 && (
            <div className={styles.diffHeaderActions}>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={allCollapsed ? t("Expand all") : t("Collapse all")}
                title={allCollapsed ? t("Expand all") : t("Collapse all")}
                onClick={() => {
                  pendingAnchor.current = { key: selectedKey, offset: 0 };
                  setCollapsed(new Set(allCollapsed ? [] : entryKeys));
                }}
              >
                {allCollapsed ? <CaretDoubleDown /> : <CaretDoubleUp />}
              </Button>
              {navigate && (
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
                    onClick={() => navigate(entries[index - 1]!)}
                  >
                    <ArrowLeft />
                  </Button>
                  <span>
                    {index + 1} / {entries.length}
                  </span>
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    aria-label={t("Next file")}
                    title={t("Next file")}
                    disabled={index >= entries.length - 1}
                    onClick={() => navigate(entries[index + 1]!)}
                  >
                    <ArrowRight />
                  </Button>
                </nav>
              )}
            </div>
          )}
        </div>
      )}
      <div
        className={`${styles.diffScroll} a13n-scrollbar`}
        ref={scroll}
        onScroll={syncScroll}
      >
        {entries.slice(windowStart, windowEnd).map((entry, offset) => {
          const position = windowStart + offset;
          const key = entryKeys[position]!;
          return (
            <DiffCard
              key={key}
              entryKey={key}
              last={position === entries.length - 1}
              bodyId={`${id}-${encodeURIComponent(key)}`}
              selection={entry}
              nearby={
                visible &&
                (position === index ||
                  position === index + 1 ||
                  nearViewport.has(key))
              }
              bodyHeights={bodyHeights}
              collapsed={collapsed.has(key)}
              onToggle={() =>
                setCollapsed((previous) => {
                  const next = new Set(previous);
                  if (!next.delete(key)) next.add(key);
                  return next;
                })
              }
              threadId={threadId}
              openFile={openFile}
            />
          );
        })}
      </div>
    </section>
  );
}

function DiffCard({
  selection,
  entryKey,
  last,
  bodyId,
  nearby,
  bodyHeights,
  collapsed,
  onToggle,
  threadId,
  openFile,
}: {
  selection: DiffSelection;
  entryKey: string;
  last: boolean;
  bodyId: string;
  nearby: boolean;
  bodyHeights: Map<string, number>;
  collapsed: boolean;
  onToggle: () => void;
  threadId?: string;
  openFile: (path: string, line?: number) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const header = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const active = nearby && !collapsed;
  const [hunk, setHunk] = useState<{
    revision: string;
    index: number;
    line: number;
    topMargin: number;
  }>();
  useLayoutEffect(() => {
    if (!active) setHunk(undefined);
  }, [active]);
  const diff = useQuery({
    queryKey: ["native", "diff", selection],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/host/git/diff", {
          params: { query: selection },
          signal,
        }),
      ),
    enabled: active,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const value = active ? diff.data : undefined;
  useLayoutEffect(() => {
    const element = body.current;
    if (!value || !element) return;
    const measure = () => {
      const height = element.getBoundingClientRect().height;
      if (height > 0) bodyHeights.set(entryKey, height);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [bodyHeights, entryKey, value]);
  const text = value?.presentation === "text" ? value.text : null;
  const patch = useMemo(() => {
    if (text == null) return null;
    const lines = patchLines(text);
    const hunks: number[] = [];
    let added = 0;
    let deleted = 0;
    for (const [index, line] of lines.entries()) {
      if (line.kind === "hunk") hunks.push(index + 1);
      if (line.kind === "addition") added++;
      if (line.kind === "deletion") deleted++;
    }
    return { lines, hunks, added, deleted };
  }, [text]);
  const disabled = diff.isFetching || !!diff.error;
  const currentHunk =
    hunk && hunk.revision === value?.revision ? hunk : undefined;
  const hunkIndex = currentHunk?.index ?? -1;
  const label =
    selection.comparison === "staged"
      ? t("HEAD → index")
      : selection.comparison === "unstaged"
        ? t("Index → worktree")
        : selection.comparison === "branch"
          ? value?.base_ref
            ? t("{{base}} → HEAD", { base: value.base_ref })
            : t("Branch → HEAD")
          : t("New file");
  const filePath = gitPath(selection.repository_path, selection.path);
  const jump = (index: number) => {
    const line = patch?.hunks[index];
    if (value && line !== undefined)
      setHunk({
        revision: value.revision,
        index,
        line,
        topMargin: (header.current?.offsetHeight ?? 0) + 4,
      });
  };
  const toggleLabel = collapsed ? t("Expand diff") : t("Collapse diff");

  return (
    <article
      className={styles.diffCard}
      data-diff-key={entryKey}
      data-last-diff={last || undefined}
      aria-label={`${selection.path} · ${label}`}
    >
      <div className={styles.diffHeader} ref={header}>
        <Button
          size="icon-sm"
          variant="ghost"
          aria-label={toggleLabel}
          title={toggleLabel}
          aria-expanded={!collapsed}
          aria-controls={bodyId}
          onClick={onToggle}
        >
          {collapsed ? <CaretRight /> : <CaretDown />}
        </Button>
        <div className={styles.diffFileLabel} title={selection.path}>
          <DiffFileIdentity path={selection.path} />
        </div>
        <span className={styles.diffSummary} title={t("Unified diff")}>
          <span>{label}</span>
          {patch && (
            <>
              <span className={styles.addedCount}>+{patch.added}</span>
              <span className={styles.deletedCount}>−{patch.deleted}</span>
            </>
          )}
        </span>
        <div className={styles.diffHeaderActions}>
          {!collapsed && !!patch?.hunks.length && (
            <nav
              className={styles.changeNavigation}
              aria-label={t("Review changed lines")}
            >
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Previous change")}
                title={t("Previous change")}
                disabled={hunkIndex <= 0}
                onClick={() => jump(hunkIndex - 1)}
              >
                <ArrowUp />
              </Button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Next change")}
                title={t("Next change")}
                disabled={hunkIndex >= patch.hunks.length - 1}
                onClick={() => jump(hunkIndex + 1)}
              >
                <ArrowDown />
              </Button>
            </nav>
          )}
          {value && patch && (
            <DiffCaptureAction
              source={{ diff: value }}
              threadId={threadId}
              disabled={disabled}
            />
          )}
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t("Open in Files")}
            title={t("Open in Files")}
            onClick={() => openFile(filePath)}
          >
            <ArrowSquareOut />
          </Button>
        </div>
      </div>
      <div
        className={styles.diffBody}
        id={bodyId}
        hidden={collapsed}
        ref={body}
      >
        {!collapsed && (
          <>
            {active && (
              <ErrorNotice
                error={diff.error}
                retry={() => void diff.refetch()}
              />
            )}
            {!value && (!active || !diff.error) && (
              <div
                className={styles.diffPlaceholder}
                style={{ minHeight: bodyHeights.get(entryKey) }}
              >
                {active && diff.isFetching && (
                  <span role="status">{t("Reading comparison…")}</span>
                )}
              </div>
            )}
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
                {patch ? (
                  <PatchEditor
                    value={value}
                    threadId={threadId}
                    disabled={disabled}
                    lines={patch.lines}
                    lineJump={currentHunk}
                    openLine={
                      selection.comparison === "unstaged" ||
                      selection.comparison === "untracked"
                        ? (line) => openFile(filePath, line)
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
                      {t("Repository: {{path}}", {
                        path: value.repository.root,
                      })}
                    </p>
                    <p>
                      {t("HEAD: {{head}}", {
                        head:
                          value.repository.head_oid ??
                          t("Empty tree (unborn HEAD)"),
                      })}
                    </p>
                    <p>
                      {t("Index: {{revision}}", {
                        revision: value.index_revision,
                      })}
                    </p>
                    <p>
                      {t("Diff revision: {{revision}}", {
                        revision: value.revision,
                      })}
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
          </>
        )}
      </div>
    </article>
  );
}
