import { useTranslation } from "../i18n";
import { useRef, useState, type ReactNode } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { Badge, Button, Input, ModalFrame, ScrollArea } from "a13n-ui";
import {
  ArrowUpIcon,
  CaretRightIcon,
  FolderIcon,
  DesktopIcon,
  PlusIcon,
  PencilSimpleIcon,
  ArrowLineUpIcon,
  XIcon,
} from "@phosphor-icons/react";
import { useSetup, useStatus, useTransport } from "../transport/context";
import { result } from "../transport/client";
import { basename, parentPath } from "../native/buffer";
import { ErrorNotice, TextField } from "../shell/ui";
import environmentStyles from "./environments.module.css";
import styles from "./project-folders.module.css";

export function ProjectFolders({
  roots,
  allowEmpty = false,
  defaultIndex,
  headerAction,
  resultNotice,
  onChange,
}: {
  roots: { path: string }[];
  allowEmpty?: boolean;
  defaultIndex?: number;
  headerAction?: ReactNode;
  resultNotice?: ReactNode;
  onChange: (roots: { path: string }[]) => void;
}) {
  const { t } = useTranslation();
  const status = useStatus();
  const setup = useSetup();
  const { client } = useTransport();
  const addButton = useRef<HTMLButtonElement>(null);
  const [browsing, setBrowsing] = useState(false);
  const [editing, setEditing] = useState<{ index: number; path: string }>();
  const picker = useMutation({
    mutationFn: () => result(client.POST("/api/host/files/pick-directory")),
  });
  const empty = roots.findIndex((root) => !root.path.trim());
  const update = (index: number, path: string) => {
    if (!path.trim() || roots[index]?.path === path) return;
    onChange(
      index === roots.length
        ? [...roots, { path }]
        : roots.map((root, i) => (i === index ? { ...root, path } : root)),
    );
  };
  const closeBrowser = () => {
    setBrowsing(false);
    picker.reset();
  };
  const select = (path: string) => {
    if (!roots.some((root) => root.path === path))
      update(empty >= 0 ? empty : roots.length, path);
    closeBrowser();
    setEditing(undefined);
  };
  const addFolder = () => {
    if (status.data?.features?.file_manager) {
      picker.mutate(undefined, {
        onSuccess: (path) => {
          if (path) select(path);
        },
        onError: () => setBrowsing(true),
      });
    } else if (status.data?.features?.host_files) {
      setBrowsing(true);
    } else setEditing({ index: empty >= 0 ? empty : roots.length, path: "" });
  };
  const folderLabel = (index: number) =>
    index === 0
      ? t("Server directory")
      : t("Additional server directory {{number}}", { number: index });
  const commitEdit = (path: string) => {
    if (!editing) return;
    update(editing.index, path);
    setEditing(undefined);
  };
  const draftInput = (label: string) =>
    editing && (
      <Input
        aria-label={label}
        value={editing.path}
        placeholder="/path/to/project"
        autoFocus
        autoComplete="off"
        data-folder-draft={roots[editing.index]?.path ?? ""}
        required={!!roots[editing.index]?.path}
        pattern=".*\S.*"
        onChange={(event) =>
          setEditing({ ...editing, path: event.target.value })
        }
        onBlur={(event) => {
          if (event.currentTarget.validity.valid)
            commitEdit(event.currentTarget.value);
        }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === "Enter") {
            event.preventDefault();
            event.stopPropagation();
            if (!event.currentTarget.reportValidity()) return;
            if (document.activeElement === event.currentTarget)
              event.currentTarget.blur();
            else commitEdit(event.currentTarget.value);
          }
          if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            event.currentTarget.value = roots[editing.index]?.path ?? "";
            event.currentTarget.blur();
            setEditing(undefined);
          }
        }}
      />
    );
  return (
    <div className={styles.folders}>
      <div className={styles.folderHeading}>
        <div className={environmentStyles.heading}>
          <DesktopIcon aria-hidden />
          <div>
            <h4>{t("Local environment")}</h4>
            <p>{t("The computer running Harness.")}</p>
          </div>
        </div>
        <div className={styles.folderActions}>
          {headerAction}
          <Button
            ref={addButton}
            className={environmentStyles.edgeAction}
            type="button"
            variant="ghost"
            size="sm"
            onClick={addFolder}
            loading={picker.isPending}
            disabled={
              status.isPending || browsing || (empty < 0 && roots.length >= 64)
            }
          >
            <PlusIcon />
            {t("Add directory")}
          </Button>
        </div>
      </div>
      {resultNotice}
      {!roots.length && !editing && (
        <p className={styles.emptyFolders}>{t("Chat files only")}</p>
      )}
      {roots.map((root, index) => {
        const label = folderLabel(index);
        return (
          <div key={index} className={styles.folder}>
            <FolderIcon aria-hidden />
            {editing?.index === index ? (
              draftInput(label)
            ) : (
              <div className={styles.folderPath} title={root.path}>
                <div className={styles.folderTitle}>
                  <strong>
                    {basename(root.path) || root.path || t("Empty directory")}
                  </strong>
                  {defaultIndex === index && (
                    <Badge variant="secondary">{t("Default")}</Badge>
                  )}
                </div>
                <span dir="auto">{root.path}</span>
              </div>
            )}
            {index > 0 && (
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("Move directory {{number}} to first", {
                  number: index + 1,
                })}
                title={t("Move to first")}
                onClick={() => {
                  setEditing(undefined);
                  onChange([root, ...roots.filter((_, i) => i !== index)]);
                }}
              >
                <ArrowLineUpIcon />
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={t("Edit directory {{number}}", { number: index + 1 })}
              title={t("Edit directory {{number}}", { number: index + 1 })}
              onClick={() => setEditing({ index, path: root.path })}
            >
              <PencilSimpleIcon />
            </Button>
            {(allowEmpty || roots.length > 1) && (
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("Remove directory {{number}}", {
                  number: index + 1,
                })}
                onClick={() => {
                  setEditing(undefined);
                  onChange(roots.filter((_, i) => i !== index));
                }}
              >
                <XIcon />
              </Button>
            )}
          </div>
        );
      })}
      {editing?.index === roots.length && (
        <div className={styles.folder}>
          <FolderIcon aria-hidden />
          {draftInput(folderLabel(editing.index))}
        </div>
      )}
      {!browsing && <ErrorNotice error={picker.error} />}
      <ModalFrame
        open={browsing}
        onOpenChange={(open) => {
          if (!open) closeBrowser();
        }}
        title={t("Browse server directories")}
        closeLabel={t("Close")}
        finalFocus={addButton}
      >
        {browsing && (
          <DirectoryBrowser
            initialPath={
              roots.find((root) => root.path.trim())?.path ||
              setup.data?.suggested_project_path ||
              ""
            }
            select={select}
            close={closeBrowser}
          />
        )}
      </ModalFrame>
    </div>
  );
}

type Cursor = { offset: number; revision?: string };
function DirectoryBrowser({
  initialPath,
  select,
  close,
}: {
  initialPath: string;
  select: (path: string) => void;
  close: () => void;
}) {
  const { client } = useTransport();
  const { t } = useTranslation();
  const queries = useQueryClient();
  const [path, setPath] = useState(initialPath);
  const [input, setInput] = useState(initialPath);
  const listing = useInfiniteQuery({
    queryKey: ["project-directory", path],
    initialPageParam: { offset: 0 } as Cursor,
    queryFn: ({ pageParam, signal }) =>
      result(
        client.GET("/api/host/files", {
          params: { query: { path, ...pageParam } },
          signal,
        }),
      ),
    getNextPageParam: (last): Cursor | undefined =>
      last.next_offset === null
        ? undefined
        : { offset: last.next_offset, revision: last.directory.revision },
    enabled: !!path,
    refetchOnMount: "always",
  });
  const navigate = (next: string) => {
    setInput(next);
    setPath(next);
  };
  const current = listing.data?.pages[0]?.resolved_path;
  const entries =
    listing.data?.pages
      .flatMap((page) => page.entries)
      .filter(
        (entry) => entry.kind === "directory" || entry.kind === "symlink",
      ) ?? [];
  return (
    <section
      className={styles.browser}
      onKeyDown={(event) => {
        if (event.key === "Enter" && event.target instanceof HTMLInputElement) {
          event.preventDefault();
          if (input.trim()) navigate(input.trim());
        }
      }}
    >
      <div className={styles.row}>
        <TextField
          label={t("Browse server path")}
          value={input}
          onChange={setInput}
        />
        <Button
          type="button"
          variant="outline"
          disabled={!input.trim()}
          onClick={() => navigate(input.trim())}
        >
          {t("Go")}
        </Button>
      </div>
      <div className={styles.toolbar}>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={!path || parentPath(current || path) === (current || path)}
          onClick={() => navigate(parentPath(current || path))}
        >
          <ArrowUpIcon />
          {t("Parent directory")}
        </Button>
        <span className={styles.path} title={current || path}>
          {basename(current || path)}
        </span>
      </div>
      <ErrorNotice
        error={listing.error}
        retry={() =>
          void queries.resetQueries({
            queryKey: ["project-directory", path],
            exact: true,
          })
        }
      />
      {listing.isFetching && (
        <small role="status">{t("Reading directory…")}</small>
      )}
      <ScrollArea autoHeight scrollbarGutter className={styles.entries}>
        {entries.map((entry) => (
          <button
            type="button"
            key={entry.path}
            className={styles.entry}
            onClick={() => navigate(entry.path)}
          >
            <FolderIcon />
            <span>{basename(entry.path)}</span>
            {entry.kind === "symlink" && <small>{t("Link")}</small>}
            <CaretRightIcon />
          </button>
        ))}
        {listing.isSuccess && !entries.length && (
          <small className={styles.hint}>
            {listing.hasNextPage
              ? t("No directories on this page. Load more to continue.")
              : t("No subdirectories.")}
          </small>
        )}
        {listing.hasNextPage && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            loading={listing.isFetchingNextPage}
            onClick={() => void listing.fetchNextPage()}
          >
            {t("Load more entries")}
          </Button>
        )}
      </ScrollArea>
      <div className={styles.toolbar}>
        <Button
          type="button"
          size="sm"
          disabled={!current || listing.isFetching || listing.isError}
          variant="outline"
          onClick={() => current && select(current)}
        >
          {t("Use this directory")}
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={close}>
          {t("Cancel")}
        </Button>
      </div>
    </section>
  );
}
