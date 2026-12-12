import { ChatText, NotePencil } from "@phosphor-icons/react";
import { Button, SearchPicker } from "a13n-ui";
import { Link, NavLink, useMatch, useSearchParams } from "react-router";
import type { TFunction } from "i18next";
import { BOT_THREAD_ID } from "../bot-identity";
import { useTranslation } from "../i18n";
import { ErrorNotice, PageHeader } from "../shell/ui";
import { useProjects } from "../transport/context";
import type { Schema } from "../transport/client";
import { conversationTitle } from "./local-input";
import { useDiscardNewDraft } from "./new-draft-session";
import {
  useDraftCounts,
  useExistingUnsentDrafts,
  useNewDrafts,
} from "./unsent";
import row from "../shell/navigation-row.module.css";
import styles from "./drafts-page.module.css";

export function draftPath(draftId: string) {
  return `/drafts/${encodeURIComponent(draftId)}`;
}

export function draftsPath(projectId?: string | null) {
  return projectId
    ? `/drafts?${new URLSearchParams({ project: projectId })}`
    : "/drafts";
}

export function draftPreview(draft: Schema<"NewDraftSummary">, t: TFunction) {
  return (
    draft.preview_text?.trim() ||
    (draft.attachment_count
      ? t("{{count, number}} attachments", { count: draft.attachment_count })
      : t("Untitled draft"))
  );
}

export function DraftsNavigation() {
  const { t } = useTranslation();
  const { otherCount } = useDraftCounts();
  const onDraftsPage = !!useMatch("/drafts");
  if (!otherCount && !onDraftsPage) return null;
  return (
    <NavLink to="/drafts" end className={`${row.row} ${styles.navigation}`}>
      <NotePencil aria-hidden="true" />
      <span>{t("Drafts")}</span>
      {otherCount > 0 && (
        <span className={styles.count}>
          {t("{{count, number}}", { count: otherCount })}
        </span>
      )}
    </NavLink>
  );
}

function DraftTime({
  timestamp,
  locale,
  unsent,
}: {
  timestamp: string;
  locale: string;
  unsent: boolean;
}) {
  const { t } = useTranslation();
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return null;
  const now = new Date();
  const format: Intl.DateTimeFormatOptions =
    date.toDateString() === now.toDateString()
      ? { hour: "numeric", minute: "2-digit" }
      : {
          month: "short",
          day: "numeric",
          ...(date.getFullYear() === now.getFullYear()
            ? {}
            : { year: "numeric" }),
        };
  return (
    <time
      dateTime={timestamp}
      title={
        unsent
          ? t("Unsent since {{time}}", { time: date.toLocaleString(locale) })
          : date.toLocaleString(locale)
      }
    >
      {date.toLocaleString(locale, format)}
    </time>
  );
}

export function DraftsPage() {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage ?? i18n.language;
  const [search, setSearch] = useSearchParams();
  const projectId = search.get("project") ?? "";
  const projects = useProjects();
  const drafts = useNewDrafts();
  const existing = useExistingUnsentDrafts();
  const discard = useDiscardNewDraft();
  const projectLabel = (id?: string | null) =>
    id
      ? (projects.data?.find((project) => project.project_id === id)?.name ??
        id)
      : t("Without a project");
  const rows = [
    ...(drafts.data ?? []).map((draft) => ({
      id: draft.draft_id,
      title: draftPreview(draft, t),
      projectId: draft.project_id,
      badge: draft.coordinator_thread_id
        ? t("Coordinator worker")
        : draft.coordinator
          ? t("Coordinator")
          : t("New chat"),
      updated: draft.updated_at,
      attachments: draft.preview_text?.trim()
        ? (draft.attachment_count ?? 0)
        : 0,
      href: draftPath(draft.draft_id),
      isNew: true,
    })),
    ...[...existing.inputs].flatMap(([id, since]) => {
      const thread = existing.byId.get(id);
      if (!thread && id !== BOT_THREAD_ID) return [];
      return [
        {
          id,
          title: thread ? conversationTitle(thread) : t("Bot"),
          projectId: thread?.configuration.project_id,
          badge: t("Unsent reply"),
          updated: since,
          attachments: 0,
          href:
            id === BOT_THREAD_ID
              ? "/bot"
              : `/threads/${encodeURIComponent(id)}?compose=1`,
          isNew: false,
        },
      ];
    }),
  ]
    .filter((item) => !projectId || item.projectId === projectId)
    .sort((a, b) => Date.parse(b.updated) - Date.parse(a.updated));
  const loading = drafts.isPending || existing.isPending;
  const readError = drafts.error ?? existing.error;
  return (
    <section className={styles.page} aria-label={t("Drafts")}>
      <PageHeader
        title={t("Drafts")}
        actions={
          <SearchPicker
            label={t("Filter drafts by project")}
            placeholder={t("All projects")}
            emptyMessage={t("No projects found.")}
            value={projectId}
            onValueChange={(value) => {
              const next = new URLSearchParams(search);
              if (value) next.set("project", value);
              else next.delete("project");
              setSearch(next, { replace: true });
            }}
            groups={[
              {
                label: t("Projects"),
                options: [
                  { value: "", label: t("All projects") },
                  ...(projects.data ?? []).map((project) => ({
                    value: project.project_id,
                    label: project.name,
                  })),
                  ...(projectId &&
                  !projects.data?.some(
                    (project) => project.project_id === projectId,
                  )
                    ? [{ value: projectId, label: projectLabel(projectId) }]
                    : []),
                ],
              },
            ]}
          />
        }
      />
      <ErrorNotice
        inline
        error={readError}
        retry={() => {
          void drafts.refetch();
          existing.refetch();
        }}
      />
      <ErrorNotice inline error={discard.error} />
      {loading && !rows.length && <p role="status">{t("Loading drafts…")}</p>}
      {!rows.length && !loading && !readError && (
        <div className={styles.empty}>
          <NotePencil aria-hidden="true" />
          <h2>{t("No drafts")}</h2>
          <Link
            to={
              projectId
                ? `/new?${new URLSearchParams({ project: projectId })}`
                : "/new"
            }
          >
            {t("New chat")}
          </Link>
        </div>
      )}
      {!!rows.length && (
        <ul className={styles.list}>
          {rows.map((item) => (
            <li className={styles.entry} key={item.id}>
              <Link className={styles.link} to={item.href}>
                {item.isNew ? (
                  <NotePencil aria-hidden="true" />
                ) : (
                  <ChatText aria-hidden="true" />
                )}
                <span className={styles.entryText}>
                  <span className={styles.title} title={item.title}>
                    {item.title}
                  </span>
                  <span className={styles.metadata}>
                    {projectLabel(item.projectId)}
                    <span aria-hidden="true">·</span>
                    {item.badge}
                    {item.attachments > 0 && (
                      <>
                        <span aria-hidden="true">·</span>
                        {t("{{count, number}} attachments", {
                          count: item.attachments,
                        })}
                      </>
                    )}
                  </span>
                </span>
                <DraftTime
                  timestamp={item.updated}
                  locale={locale}
                  unsent={!item.isNew}
                />
              </Link>
              <span className={styles.entryActions}>
                {item.isNew && (
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={
                      discard.isPending && discard.variables === item.id
                    }
                    onClick={() => discard.mutate(item.id)}
                  >
                    {t("Discard")}
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
