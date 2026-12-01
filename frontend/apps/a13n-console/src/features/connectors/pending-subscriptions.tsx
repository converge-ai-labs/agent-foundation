import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button, SettingsSection } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useAuth, useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import type { Schema } from "../../shared/api";
import { ErrorNotice } from "../../shared/feedback";
import {
  subscriptionStore,
  submitSubscriptions,
  type SubscriptionPlan,
} from "./event-drafts";
import { EventWebhook, useEventWebhook } from "./event-webhook";
import styles from "./events.module.css";

/** Resumes new-connection subscriptions only after the Service confirms authorization. */
export function PendingSubscriptions({
  connection,
  onView,
}: {
  connection: Schema["Connection"];
  onView: () => void;
}) {
  const auth = useAuth(),
    { workspace } = useWorkspace();
  const userId = auth.data!.user.value.id;
  return (
    <SubscriptionContinuation
      key={`${userId}:${workspace.id}:${connection.id}`}
      userId={userId}
      connection={connection}
      onView={onView}
    />
  );
}
function SubscriptionContinuation({
  userId,
  connection,
  onView,
}: {
  userId: string;
  connection: Schema["Connection"];
  onView: () => void;
}) {
  const client = useClient(),
    { workspace, can } = useWorkspace(),
    { t } = useTranslation(),
    cache = useQueryClient();
  const store = useMemo(
    () => subscriptionStore(userId, workspace.id, connection.id),
    [userId, workspace.id, connection.id],
  );
  const [plan, setPlan] = useState(store.read);
  const started = useRef(false),
    active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const webhook = useEventWebhook(connection.connector_provider_id!, !!plan);
  const ready =
    connection.status === "ready" &&
    connection.enabled &&
    !connection.authorization_pending &&
    can("write") &&
    !!webhook.data?.configured;
  const persist = (next: SubscriptionPlan) => {
    store.write(next);
    setPlan(next);
  };
  const submit = useMutation({
    mutationFn: (retry: boolean) =>
      plan
        ? submitSubscriptions(
            client,
            workspace.id,
            plan,
            persist,
            retry,
            () => active.current,
          )
        : Promise.resolve(),
    onSettled: () =>
      cache.invalidateQueries({
        queryKey: ["connector-events", workspace.id, connection.id],
      }),
  });
  useEffect(() => {
    if (started.current || !plan || !ready) return;
    started.current = true;
    if (plan.items.some((item) => item.state === "queued"))
      submit.mutate(false);
  }, [plan, ready, submit]);
  if (!plan) return null;
  const remaining = plan.items.some((item) => item.state !== "created");
  return (
    <SettingsSection
      title={t("Selected event subscriptions")}
      description={t(
        "Your connection is kept if a subscription fails. Retry only the unfinished subscriptions.",
      )}
    >
      <div className={styles.stack}>
        {connection.status !== "ready" || connection.authorization_pending ? (
          <p role="status">
            {t("Complete authorization to create the selected subscriptions.")}
          </p>
        ) : null}
        {remaining && !webhook.data?.configured && (
          <EventWebhook providerId={connection.connector_provider_id!} />
        )}
        <div className={styles.list}>
          {plan.items.map((item) => (
            <div className={styles.subscription} key={item.key}>
              <div className={styles.identity}>
                <strong>{item.body.name}</strong>
                <span>{item.body.event_type}</span>
              </div>
              <span>
                {t(
                  item.state === "created"
                    ? "Subscription saved"
                    : submit.isPending
                      ? "Creating subscriptions…"
                      : item.state === "failed"
                        ? "Needs retry"
                        : "Waiting for authorization",
                )}
              </span>
              {!submit.isPending && item.error && (
                <p role="alert">{t(item.error)}</p>
              )}
            </div>
          ))}
        </div>
        <ErrorNotice error={submit.error} />
        <div className={styles.actions}>
          {remaining && (
            <Button
              type="button"
              disabled={!ready || submit.isPending}
              loading={submit.isPending}
              onClick={() => submit.mutate(true)}
            >
              {t("Retry unfinished subscriptions")}
            </Button>
          )}
          {plan.items.some((item) => item.state === "created") && (
            <Button type="button" variant="outline" onClick={onView}>
              {t("View subscriptions")}
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            disabled={submit.isPending}
            onClick={() => {
              store.clear();
              setPlan(null);
            }}
          >
            {t(remaining ? "Discard pending selections" : "Dismiss")}
          </Button>
        </div>
        <p className={styles.note}>
          {t(
            "Saved subscriptions continue setup in Events. Discarding selections does not remove saved subscriptions.",
          )}
        </p>
      </div>
    </SettingsSection>
  );
}
