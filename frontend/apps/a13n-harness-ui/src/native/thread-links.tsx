import { useState } from "react";
import {
  useMutation,
  useQuery,
  useQueryClient,
  type Query,
} from "@tanstack/react-query";
import {
  Folder,
  GitBranch,
  GitDiff,
  LinkSimple,
  LinkSimpleBreak,
  Terminal,
} from "@phosphor-icons/react";
import { Button, MenuItem, MenuSeparator, ScrollArea } from "a13n-ui";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { scheduleRefresh } from "../conversations/refresh";
import { useBackground } from "../conversations/background-context";
import { ActivityGroup } from "../conversations/activity-group";
import { ActivityRow } from "../conversations/activity-row";
import {
  SECTION_LABELS,
  type LinkSection,
} from "../conversations/background-work";
import { ViewLink } from "./view-link";
import {
  compactUrlLabel,
  UrlIcon,
  urlHostname,
  UrlStatusBadge,
} from "./url-link-display";
import { result, type Schema } from "../transport/client";
import { useStatus, useTransport } from "../transport/context";
import backgroundStyles from "../conversations/background.module.css";
import styles from "./thread-links.module.css";

export const threadLinksKey = (threadId: string) =>
  ["thread-links", threadId] as const;

export type ThreadLinkActions = {
  openChanges?: (path: string) => void;
  openFiles?: (path: string) => void;
  openTerminal?: (path: string) => void;
};

export function threadLinksLists(data?: Schema<"ThreadLinksView">) {
  return {
    worktrees: Array.isArray(data?.worktrees) ? data.worktrees : [],
    urls: Array.isArray(data?.urls) ? data.urls : [],
  };
}

const deferredRetries = new WeakMap<
  object,
  { revision: number; attempt: number; delay: number }
>();

export function deferredThreadLinksInterval(
  query: Query<Schema<"ThreadLinksView">>,
): number | false {
  if (!query.state.data?.refresh_deferred) {
    deferredRetries.delete(query);
    return false;
  }
  const revision = query.state.dataUpdateCount + query.state.errorUpdateCount;
  const previous = deferredRetries.get(query);
  if (previous?.revision === revision) return previous.delay;
  const attempt = (previous?.attempt ?? -1) + 1;
  const delay =
    Math.min(60_000, 5_000 * 2 ** Math.min(attempt, 4)) *
    (0.8 + 0.2 * Math.random());
  deferredRetries.set(query, { revision, attempt, delay });
  return delay;
}

export function useThreadLinks(threadId?: string) {
  const { client, shareId } = useTransport();
  return useQuery({
    queryKey: threadLinksKey(threadId ?? ""),
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/links", {
          params: {
            path: { thread_id: threadId! },
            query: { refresh: "background" },
          },
          signal,
        }),
      ),
    enabled: !!threadId && !shareId,
    refetchInterval: deferredThreadLinksInterval,
    refetchOnWindowFocus: false,
    retry: false,
  });
}

export function useWorktreeMode(path: string | undefined) {
  const { client, shareId } = useTransport();
  const hostGit = useStatus().data?.features?.host_git;
  const query = useQuery({
    queryKey: ["native", "worktree-mode", path],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/host/git/repository", {
          params: { query: { path: path! } },
          signal,
        }),
      ),
    enabled: !!path && !!hostGit && !shareId,
    refetchOnWindowFocus: false,
    retry: false,
  });
  return !!path && !!hostGit && !shareId && query.data?.state === "repository";
}

function useUnlinkThreadResource(threadId: string) {
  const { client } = useTransport();
  const query = useQueryClient();
  return useMutation({
    mutationFn: (body: Schema<"UnlinkThreadResource">) =>
      client.DELETE("/api/threads/{thread_id}/links", {
        params: { path: { thread_id: threadId } },
        body,
      }),
    onSuccess: () =>
      scheduleRefresh(
        query,
        (candidate) =>
          candidate.queryKey[0] === "thread-links" &&
          candidate.queryKey[1] === threadId,
        0,
      ),
  });
}

function pathBasename(path: string) {
  return path.split(/[/\\]/).filter(Boolean).at(-1) ?? path;
}

function WorktreeItems({
  items,
  actions,
  unlinkPending,
  onUnlink,
}: {
  items: Schema<"ThreadLinksView">["worktrees"];
  actions?: ThreadLinkActions;
  unlinkPending: boolean;
  onUnlink: (path: string) => void;
}) {
  const { t } = useTranslation();
  const [openPath, setOpenPath] = useState<string | null>(null);
  return (
    <ul>
      {items.map((link) => {
        const name = pathBasename(link.path);
        const available = link.state === "ready" || link.state === "detached";
        const openChanges = available && actions?.openChanges;
        const openFiles = link.state !== "removed" && actions?.openFiles;
        const openTerminal = link.state !== "removed" && actions?.openTerminal;
        const canOpen = openChanges || openFiles || openTerminal;
        return (
          <ActivityRow
            key={link.path}
            open={openPath === link.path}
            onOpenChange={(open) =>
              setOpenPath((current) =>
                open ? link.path : current === link.path ? null : current,
              )
            }
            icon={<GitBranch aria-hidden />}
            title={link.label ? `${link.label} · ${name}` : name}
            tooltip={link.path}
            description={
              <span title={link.head_oid ?? link.branch ?? undefined}>
                {link.branch ??
                  (link.state === "detached"
                    ? t("Detached HEAD") +
                      (link.head_oid ? ` · ${link.head_oid.slice(0, 7)}` : "")
                    : link.state === "removed"
                      ? t("Removed")
                      : t("Status unavailable"))}
              </span>
            }
            menu={
              canOpen || !link.implicit ? (
                <>
                  {openChanges && (
                    <MenuItem onClick={() => openChanges(link.path)}>
                      <GitDiff />
                      {t("Changes")}
                    </MenuItem>
                  )}
                  {openFiles && (
                    <MenuItem onClick={() => openFiles(link.path)}>
                      <Folder />
                      {t("Files")}
                    </MenuItem>
                  )}
                  {openTerminal && (
                    <MenuItem onClick={() => openTerminal(link.path)}>
                      <Terminal />
                      {t("Terminal")}
                    </MenuItem>
                  )}
                  {!link.implicit && (
                    <>
                      {canOpen && <MenuSeparator />}
                      <MenuItem
                        disabled={unlinkPending}
                        onClick={() => onUnlink(link.path)}
                      >
                        <LinkSimpleBreak />
                        {t("Unlink")}
                      </MenuItem>
                    </>
                  )}
                </>
              ) : null
            }
          />
        );
      })}
    </ul>
  );
}

function UrlItems({
  items,
  unlinkPending,
  onUnlink,
}: {
  items: Schema<"ThreadLinksView">["urls"];
  unlinkPending: boolean;
  onUnlink: (url: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <ul>
      {items.map((link) => {
        const host = urlHostname(link.url);
        const artifact = link.artifact;
        const name = artifact?.title || link.label || host;
        return (
          <ActivityRow
            key={link.url}
            href={link.url}
            icon={<UrlIcon artifact={artifact} />}
            title={name}
            tooltip={link.url}
            description={
              (artifact || name !== host) && (
                <>
                  <span>{artifact?.project_label ?? host}</span>
                  {artifact && (
                    <span className={styles.artifactNumber}>
                      {compactUrlLabel(link)}
                    </span>
                  )}
                  <UrlStatusBadge artifact={artifact} />
                </>
              )
            }
            action={
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={t("Unlink")}
                title={t("Unlink")}
                disabled={unlinkPending}
                onClick={() => onUnlink(link.url)}
              >
                <LinkSimpleBreak />
              </Button>
            }
          />
        );
      })}
    </ul>
  );
}

export function ThreadLinksPreview() {
  const { t } = useTranslation();
  const bg = useBackground();
  const { threadLinks } = bg;
  const unlink = useUnlinkThreadResource(bg.threadId);
  if (!threadLinks.enabled) return null;
  const sections: readonly LinkSection[] = ["worktrees", "links"];
  return (
    <>
      {unlink.error && <ErrorNotice inline error={unlink.error} />}
      <ErrorNotice
        inline
        error={threadLinks.error}
        retry={threadLinks.refetch}
      />
      {threadLinks.isPending && (
        <p role="status" className={backgroundStyles.previewNotice}>
          {t("Loading links")}
        </p>
      )}
      {sections.map((section) => {
        const count =
          section === "worktrees"
            ? threadLinks.worktrees.length
            : threadLinks.urls.length;
        if (!count) return null;
        return (
          <ActivityGroup
            key={section}
            title={t(SECTION_LABELS[section])}
            count={count}
          >
            {section === "worktrees" ? (
              <WorktreeItems
                items={threadLinks.worktrees}
                actions={threadLinks.actions}
                unlinkPending={unlink.isPending}
                onUnlink={(path) =>
                  unlink.mutate({ kind: "worktree", target: path })
                }
              />
            ) : (
              <UrlItems
                items={threadLinks.urls}
                unlinkPending={unlink.isPending}
                onUnlink={(url) => unlink.mutate({ kind: "url", target: url })}
              />
            )}
          </ActivityGroup>
        );
      })}
    </>
  );
}

export function ThreadLinksPanel({
  threadId,
  section,
}: {
  threadId: string;
  section: LinkSection;
}) {
  const { t } = useTranslation();
  const bg = useBackground();
  const { threadLinks } = bg;
  const unlink = useUnlinkThreadResource(threadId);
  const Icon = section === "worktrees" ? GitBranch : LinkSimple;
  const label = t(SECTION_LABELS[section]);
  const itemsCount =
    section === "worktrees"
      ? threadLinks.worktrees.length
      : threadLinks.urls.length;
  return (
    <section className={backgroundStyles.panel} aria-label={label}>
      <header className={backgroundStyles.panelHeader}>
        <Icon size={18} />
        <div className={backgroundStyles.panelIdentity}>
          <h2>{label}</h2>
        </div>
        <ViewLink
          getLink={() =>
            new URL(
              "/threads/" + encodeURIComponent(threadId) + "?native=" + section,
              window.location.origin,
            ).href
          }
        />
      </header>
      <ScrollArea className={backgroundStyles.workBody} scrollFade>
        <ErrorNotice error={threadLinks.error} retry={threadLinks.refetch} />
        {unlink.error && <ErrorNotice inline error={unlink.error} />}
        {threadLinks.isPending ? (
          <p role="status">
            {t(section === "worktrees" ? "Loading worktrees" : "Loading links")}
          </p>
        ) : !threadLinks.enabled ? (
          <p className={styles.empty}>
            {t(
              section === "worktrees"
                ? "Worktrees unavailable."
                : "Links unavailable.",
            )}
          </p>
        ) : itemsCount === 0 && !threadLinks.error ? (
          <p className={styles.empty}>
            {t(section === "worktrees" ? "No worktrees yet." : "No links yet.")}
          </p>
        ) : section === "worktrees" ? (
          <WorktreeItems
            items={threadLinks.worktrees}
            actions={threadLinks.actions}
            unlinkPending={unlink.isPending}
            onUnlink={(path) =>
              unlink.mutate({ kind: "worktree", target: path })
            }
          />
        ) : (
          <UrlItems
            items={threadLinks.urls}
            unlinkPending={unlink.isPending}
            onUnlink={(url) => unlink.mutate({ kind: "url", target: url })}
          />
        )}
      </ScrollArea>
    </section>
  );
}
