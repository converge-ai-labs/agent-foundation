import { useTranslation } from "../i18n";
import type { TFunction } from "i18next";
import { Fragment, type ReactNode, useEffect, useMemo, useState } from "react";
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
} from "a13n-ui";
import {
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
export function useGitStatus(path: string, includeIgnored: boolean) {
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
    refetchOnMount: "always",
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
    refetchOnMount: "always",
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

export function Changes({
  path,
  openFile,
  selected,
  select,
  onChoices,
}: {
  path: string;
  openFile: (path: string) => void;
  selected: DiffSelection | null;
  select: (selection: DiffSelection | null, choices?: DiffSelection[]) => void;
  onChoices?: (choices: DiffSelection[]) => void;
}) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const [ignored, setIgnored] = useState(false);
  const [filter, setFilter] = useState("");
  const [view, setView] = useState<ChangeViewMode>(() =>
    readPreference("changes-view", "tree") === "list" ? "list" : "tree",
  );
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [filterCollapseState, setFilterCollapseState] = useState<{
    query: string;
    paths: Set<string>;
  }>({ query: "", paths: new Set() });
  const filterActive = filter.trim().length > 0;
  const activeCollapsed = filterActive
    ? filterCollapseState.query === filter
      ? filterCollapseState.paths
      : new Set<string>()
    : collapsed;
  const changeView = (next: ChangeViewMode) => {
    setView(next);
    writePreference("changes-view", next);
  };
  const toggleDirectory = (key: string) => {
    if (filterActive) {
      setFilterCollapseState((previous) => {
        const next = new Set(
          previous.query === filter ? previous.paths : undefined,
        );
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return { query: filter, paths: next };
      });
      return;
    }
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };
  const { discovery, status, feature, entries } = useGitStatus(path, ignored);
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
  const selectedRepo = selected?.repository_path;
  const selectedPath = selected?.path;
  const selectedComparison = selected?.comparison;
  useEffect(() => {
    if (!selectedPath || !selectedComparison || selectedRepo !== root) return;
    const ancestors = ancestorDirectoryPaths(selectedPath);
    if (!ancestors.length) return;
    const keys = ancestors.map((dir) => `${selectedComparison}:${dir}`);
    const reveal = (previous: Set<string>) => {
      if (!keys.some((key) => previous.has(key))) return previous;
      const next = new Set(previous);
      for (const key of keys) next.delete(key);
      return next;
    };
    setCollapsed(reveal);
    setFilterCollapseState((previous) => {
      const next = reveal(previous.paths);
      return next === previous.paths ? previous : { ...previous, paths: next };
    });
  }, [root, selectedComparison, selectedPath, selectedRepo]);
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
  return (
    <div className={styles.changes}>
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
          <div className={styles.directoryToolbar}>
            <SearchField
              label={t("Filter loaded changes by path")}
              placeholder={t("Filter changes…")}
              value={filter}
              onChange={setFilter}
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
          {groups.map(({ axis, rows, tree }) => (
            <details className={styles.changeGroup} key={axis} open>
              <summary title={labels[axis].title}>
                <CaretRight size={12} aria-hidden />
                <span>{labels[axis].name}</span>
                <small>
                  {rows.length}
                  {axis !== "branch" && status.hasNextPage ? "+" : ""}
                </small>
              </summary>
              {view === "tree" ? (
                <ChangeTreeList
                  scope={axis}
                  nodes={tree}
                  collapsed={activeCollapsed}
                  onToggle={toggleDirectory}
                  renderFile={(node) => {
                    const entry = node.entry;
                    return (
                      <button
                        type="button"
                        className={`${styles.changeRow} ${selected?.path === entry.path && selected.comparison === axis && selected.repository_path === repository.root ? styles.selected : ""}`}
                        key={entry.path}
                        title={changeRowTitle(entry)}
                        onClick={() =>
                          select(
                            {
                              repository_path: repository.root,
                              path: entry.path,
                              comparison: axis,
                            },
                            choices,
                          )
                        }
                      >
                        <ChangeEntryIcon path={entry.path} />
                        <span className={styles.changeLabel}>
                          <span>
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
                rows.map((entry) => (
                  <button
                    type="button"
                    className={`${styles.changeRow} ${selected?.path === entry.path && selected.comparison === axis && selected.repository_path === repository.root ? styles.selected : ""}`}
                    key={entry.path}
                    title={changeRowTitle(entry)}
                    onClick={() =>
                      select(
                        {
                          repository_path: repository.root,
                          path: entry.path,
                          comparison: axis,
                        },
                        choices,
                      )
                    }
                  >
                    <ChangeEntryIcon path={entry.path} />
                    <span>
                      {entry.original_path ? `${entry.original_path} → ` : ""}
                      {entry.path}
                    </span>
                    <small>{entryStatusText(entry, axis, t)}</small>
                  </button>
                ))
              )}
            </details>
          ))}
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
              scope="ignored"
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
                  <span>{node.name}</span>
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
}
export function DiffView({
  selection,
  threadId,
  openFile,
  choices = [],
  navigate,
}: {
  selection: DiffSelection;
  threadId?: string;
  openFile: (path: string, line?: number) => void;
  choices?: DiffSelection[];
  navigate?: (selection: DiffSelection) => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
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
  return (
    <section className={styles.file} aria-label={t("Reviewed Git diff")}>
      <div className={styles.fileHeader}>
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
            <span>{index >= 0 ? `${index + 1} / ${choices.length}` : "—"}</span>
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
