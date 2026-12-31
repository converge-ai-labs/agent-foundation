import {
  Button,
  ChoiceField,
  DisclosureSection,
  Menu,
  MenuItem,
  MenuPopup,
  MenuTrigger,
} from "a13n-ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import {
  ArrowDownIcon,
  ArrowUpIcon,
  DotsThreeOutlineVerticalIcon,
  TrashIcon,
} from "@phosphor-icons/react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../../auth/context";
import { useWorkspace } from "../../../layout/workspace";
import { data, ifMatch, rowTag, type Schema } from "../../../shared/api";
import {
  ErrorNotice,
  ErrorToast,
  Loading,
  StatePill,
  Timestamp,
} from "../../../shared/feedback";
import { Confirm } from "../../../shared/dialogs";
import { JsonView } from "../../../shared/forms";
import { conversationQueries, invalidateConversation, runPath } from "../api";
import { MessageAuthor } from "../message-author";
import { useInteractiveThread } from "./run-actions";
import { InputContent } from "./user-message";
import styles from "./cards.module.css";

/** The inbox statuses each inbox view shows. */
const VIEWS = {
  queued: ["pending"],
  consumed: ["assigned", "consumed"],
  failed: ["failed"],
} satisfies Record<string, Schema["EntryStatus"][]>;

/** What is waiting behind the current run, in the order it will be consumed. */
export function ThreadInbox({
  thread,
  className,
}: {
  thread: Schema["ThreadView"];
  /** Places the inbox on the surrounding level's grid. */
  className?: string;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace, can, basePath } = useWorkspace(),
    cache = useQueryClient();
  const interactive = useInteractiveThread(thread);
  const [state, setState] = useState<keyof typeof VIEWS>("queued");
  const query = useQuery({
    ...conversationQueries(client, workspace.id).inbox(thread, VIEWS[state]),
    enabled: can("read"),
  });
  const refresh = () => {
    void invalidateConversation(cache, workspace.id, {
      sessionId: thread.session_id,
      threadId: thread.id,
    });
  };
  const reorder = useMutation({
    mutationFn: (ids: string[]) =>
      client
        .workspace(workspace.id)
        .PUT("/api/v1/threads/{thread_id}/inbox/order", {
          params: {
            path: { thread_id: thread.id },
          },
          // The order the reader saw belongs to this version of the Thread.
          headers: ifMatch(rowTag(thread)),
          body: { entry_ids: ids },
        })
        .then(data),
    onSuccess: refresh,
  });
  if (!can("read")) return null;
  const { items = [], unavailable = [] } = query.data ?? {};
  const editable = interactive && can("run");
  const canReorder =
    editable &&
    state === "queued" &&
    query.isSuccess &&
    !query.isPlaceholderData &&
    !query.isFetching &&
    !unavailable.length &&
    !reorder.isPending;
  // The bottom queue appears only when there is something to inspect. Keep
  // errors and an explicitly selected history filter accessible.
  if (
    !query.error &&
    !reorder.error &&
    !items.length &&
    !unavailable.length &&
    (!editable || state === "queued")
  )
    return null;
  function move(index: number, offset: number) {
    if (!canReorder) return;
    const ids = items.map((item) => item.id);
    [ids[index], ids[index + offset]] = [ids[index + offset]!, ids[index]!];
    reorder.mutate(ids);
  }
  // The closed state says what is there, not a bare count beside a filter.
  const inboxSummary = (count: number, filter: string) => {
    const name = t(`state.${filter}`, { defaultValue: filter }).toLowerCase();
    return count
      ? t("{{count}} {{state}}", { count, state: name })
      : t("No {{state}} messages", { state: name });
  };
  return (
    <DisclosureSection
      className={className ? `${styles.inbox} ${className}` : styles.inbox}
      title={t("Queued messages")}
      summary={
        unavailable.length
          ? t("{{readable}} visible · {{unavailable}} unavailable", {
              readable: items.length,
              unavailable: unavailable.length,
            })
          : inboxSummary(items.length, state)
      }
    >
      <div className={styles.inboxBody}>
        <div className={styles.inboxToolbar}>
          <ChoiceField
            placeholder={t("Inbox state")}
            value={state}
            onValueChange={(value) => {
              if (
                value === "queued" ||
                value === "consumed" ||
                value === "failed"
              )
                setState(value);
            }}
            label={t("Inbox state")}
            variant="filter"
            options={[
              { value: "queued", label: t("Queued") },
              { value: "consumed", label: t("Consumed") },
              { value: "failed", label: t("Failed") },
            ]}
          />
        </div>
        <ErrorNotice
          error={query.error}
          retry={() => {
            refresh();
            void query.refetch();
          }}
        />
        <ErrorToast error={reorder.error} />
        {!!unavailable.length && (
          <div className={styles.inboxNote}>
            <p role="status">
              {t("Not all messages could be read.")}
              {editable && state === "queued" && !!items.length && (
                <> {t("Reordering is paused.")}</>
              )}
            </p>
            <details className={styles.inboxRepair}>
              <summary>{t("Repair details")}</summary>
              <p>
                {t(
                  "Share these entry IDs with your Service operator to repair the stored configuration.",
                )}
              </p>
              <ul className={styles.inboxReferences}>
                {unavailable.map(({ id }) => (
                  <li key={id}>
                    <code>{id}</code>
                  </li>
                ))}
              </ul>
            </details>
          </div>
        )}
        {query.isPending ? (
          <Loading variant="list" rows={3} />
        ) : !items.length && !unavailable.length && !query.error ? (
          <p className={styles.inboxNote}>
            {t("No messages in this inbox state.")}
          </p>
        ) : (
          items.map((item, index) => (
            <article key={item.id} className={styles.inboxItem}>
              <header>
                <StatePill state={item.status} />
                {item.kind === "message" ? (
                  <MessageAuthor
                    entryId={item.id}
                    principalId={item.principal_id}
                    submittedAt={item.created_at}
                  />
                ) : (
                  <Timestamp value={item.created_at} relative />
                )}
                <div className={styles.inboxActions}>
                  {editable && state === "queued" && (
                    <>
                      <Button
                        aria-label={t("Move message up")}
                        title={t("Move message up")}
                        variant="ghost"
                        disabled={index === 0 || !canReorder}
                        onClick={() => move(index, -1)}
                        size="icon-sm"
                        type="button"
                      >
                        <ArrowUpIcon size={13} />
                      </Button>
                      <Button
                        aria-label={t("Move message down")}
                        title={t("Move message down")}
                        variant="ghost"
                        disabled={index === items.length - 1 || !canReorder}
                        onClick={() => move(index, 1)}
                        size="icon-sm"
                        type="button"
                      >
                        <ArrowDownIcon size={13} />
                      </Button>
                    </>
                  )}
                  {editable && state === "queued" && (
                    <Menu>
                      <MenuTrigger
                        render={
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            type="button"
                            disabled={query.isPlaceholderData}
                            aria-label={t("Queued message actions")}
                            title={t("Queued message actions")}
                          />
                        }
                      >
                        <DotsThreeOutlineVerticalIcon size={13} weight="fill" />
                      </MenuTrigger>
                      <MenuPopup align="end">
                        <Confirm
                          subject={item.id}
                          onSuccess={refresh}
                          title={t("Delete queued message")}
                          description={t(
                            "Remove this message from the inbox permanently.",
                          )}
                          triggerNativeButton={false}
                          triggerElement={
                            <MenuItem
                              closeOnClick={false}
                              variant="destructive"
                            >
                              <TrashIcon size={14} />
                              {t("Delete")}
                            </MenuItem>
                          }
                          danger
                          action={() =>
                            client
                              .workspace(workspace.id)
                              .DELETE(
                                "/api/v1/threads/{thread_id}/inbox/{entry_id}",
                                {
                                  params: {
                                    path: {
                                      thread_id: thread.id,
                                      entry_id: item.id,
                                    },
                                  },
                                  headers: ifMatch(rowTag(thread)),
                                },
                              )
                          }
                        />
                      </MenuPopup>
                    </Menu>
                  )}
                </div>
              </header>
              <InputContent input={item.input} />
              {item.failure && <JsonView value={item.failure} />}
              {item.assigned_run_id && (
                <Link
                  className={styles.inboxLink}
                  to={runPath(basePath, {
                    session_id: thread.session_id,
                    thread_id: thread.id,
                    run_id: item.assigned_run_id,
                  })}
                >
                  {t("Open run")}
                </Link>
              )}
            </article>
          ))
        )}
      </div>
    </DisclosureSection>
  );
}
