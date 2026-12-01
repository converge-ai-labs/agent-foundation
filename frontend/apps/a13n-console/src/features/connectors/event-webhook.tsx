import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, SettingsSection } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data, ifMatch, rowTag } from "../../shared/api";
import { ErrorNotice, Loading } from "../../shared/feedback";
import styles from "./events.module.css";

export function useEventWebhook(providerId: string, enabled = true) {
  const client = useClient(),
    { workspace } = useWorkspace();
  const api = client.workspace(workspace.id);
  const webhook = useQuery({
    enabled,
    queryKey: ["connector-event-webhook", workspace.id, providerId],
    queryFn: ({ signal }) =>
      api
        .GET("/api/v1/connector-providers/{provider_id}/event-webhook", {
          params: { path: { provider_id: providerId } },
          signal,
        })
        .then(data),
    refetchInterval: (query) => (query.state.data?.operation ? 3000 : false),
  });
  return webhook;
}
export function EventWebhook({ providerId }: { providerId: string }) {
  const client = useClient(),
    { workspace, can } = useWorkspace(),
    { t } = useTranslation(),
    cache = useQueryClient();
  const api = client.workspace(workspace.id);
  const webhook = useEventWebhook(providerId);
  const configure = useMutation({
    mutationFn: async (rotate: boolean) => {
      if (!webhook.data) return;
      return data(
        await api.POST(
          "/api/v1/connector-providers/{provider_id}/event-webhook",
          {
            params: {
              path: { provider_id: providerId },
              query: { rotate },
              header: ifMatch(
                rowTag({ id: providerId, version: webhook.data.version }),
              ),
            },
          },
        ),
      );
    },
    onSettled: () =>
      cache.invalidateQueries({
        queryKey: ["connector-event-webhook", workspace.id, providerId],
      }),
  });
  return (
    <SettingsSection
      title={t("Event delivery")}
      description={t(
        "Receive events from this account and optionally start an agent.",
      )}
    >
      {webhook.isPending ? (
        <Loading variant="form" rows={1} />
      ) : webhook.error ? (
        <ErrorNotice error={webhook.error} />
      ) : (
        <>
          <p>
            {webhook.data?.configured
              ? t("The provider callback is configured.")
              : t(
                  "Configure the provider callback before creating subscriptions.",
                )}
          </p>
          {webhook.data?.url ? (
            <code className={styles.url}>{webhook.data.url}</code>
          ) : (
            <p>{t("Ask an operator to configure the public event URL.")}</p>
          )}
          {webhook.data?.operation && (
            <p role="status">{t("Updating callback…")}</p>
          )}
          {webhook.data?.failure && <p role="alert">{webhook.data.failure}</p>}
          {can("admin") && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={
                !webhook.data?.url ||
                (!!webhook.data.operation && !webhook.data.retryable) ||
                configure.isPending
              }
              onClick={() =>
                configure.mutate(
                  !!webhook.data?.configured && !webhook.data?.retryable,
                )
              }
            >
              {webhook.data?.retryable
                ? t("Retry callback setup")
                : webhook.data?.configured
                  ? t("Rotate signing key")
                  : t("Configure callback")}
            </Button>
          )}
          {configure.error && <ErrorNotice error={configure.error} />}
        </>
      )}
    </SettingsSection>
  );
}
