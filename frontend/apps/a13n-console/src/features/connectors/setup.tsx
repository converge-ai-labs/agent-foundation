import {
  EventPicker,
  selectedEvents,
  type EventSelection,
} from "./event-picker";
import { subscriptionPlan, subscriptionStore } from "./event-drafts";
import { useEventWebhook } from "./event-webhook";
import { Button, FormField, Input } from "a13n-ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useAuth, useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { ErrorNotice, Loading } from "../../shared/feedback";
import { FormActions } from "../../shared/forms";
import { AuthorizationFields } from "./authorization-fields";
import { withSchemaValues } from "../../shared/forms";
import { startBrowserAuthorization } from "../connections/authorization-context";
import styles from "../../shared/shared.module.css";
import local from "./connectors.module.css";
import { jsonObject, validateSettings } from "../../shared/forms";
import { ToolPrefixField, validToolPrefix } from "../connections/tool-prefix";
import { ConnectorToolPicker, MAX_TOOLS } from "./tool-picker";

type SetupTarget =
  | { connection: Schema["Connection"]; connector?: never; provider?: never }
  | {
      connection?: undefined;
      connector: Schema["ConnectorAppSummary"];
      provider: Schema["Provider"];
    };
export function ConnectionSetup({
  connection,
  connector,
  provider,
  onStarted,
  children,
}: SetupTarget & { onStarted?: () => void; children?: ReactNode }) {
  const auth = useAuth();
  const client = useClient(),
    { workspace, basePath } = useWorkspace(),
    cache = useQueryClient(),
    { t } = useTranslation();
  const created = useRef(connection);
  const [events, setEvents] = useState<EventSelection[]>([]);
  const [toolPrefix, setToolPrefix] = useState<string | boolean>(true);
  const saved =
    connection && "app" in connection.config ? connection.config : undefined;
  const [name, setName] = useState(connection?.name ?? connector?.name ?? ""),
    [setup, setSetup] = useState<Record<string, unknown>>(saved?.setup ?? {}),
    [picked, setPicked] = useState(saved?.actions);
  const providerId = connection?.connector_provider_id ?? provider!.id;
  const app = saved?.app ?? connector!.key;
  const appPath = { provider_id: providerId, app };
  const webhook = useEventWebhook(providerId, events.length > 0);
  const definition = useQuery({
    queryKey: ["connector-setup-catalog", workspace.id, providerId, app],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/connector-providers/{provider_id}/apps/{app}", {
          params: { path: appPath },
          signal,
        })
        .then(data),
  });
  const catalog = useQuery({
    queryKey: ["connector-actions", workspace.id, providerId, app],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/connector-providers/{provider_id}/apps/{app}/actions", {
          params: { path: appPath },
          signal,
        })
        .then(data),
  });
  // A new connection offers every tool while they fit; a larger app needs a choice.
  const tools =
    picked ??
    (catalog.data && catalog.data.items.length <= MAX_TOOLS
      ? catalog.data.items.map((tool) => tool.name)
      : []);
  const launch = useMutation({
    gcTime: 0,
    mutationFn: async () => {
      const selected = definition.data;
      if (
        !selected ||
        selected.unavailable_reason ||
        !selected.authentication_methods.length
      )
        throw new Error(
          selected?.unavailable_reason ??
            t("This connector is unavailable from its provider."),
        );
      const configured = withSchemaValues(selected.setup_schema, setup);
      validateSettings(selected.setup_schema, configured);
      const subscriptions = selectedEvents(events, t);
      if (!connection && !tools.length && !subscriptions.length)
        throw new Error(t("Select at least one tool or event."));
      if (subscriptions.length && !webhook.data?.configured)
        throw new Error(
          t("Configure the provider callback before creating subscriptions."),
        );
      onStarted?.();
      const config = {
        app,
        actions: tools,
        setup: jsonObject(JSON.stringify(configured)),
        ...(toolPrefix === true ? {} : { tool_prefix: toolPrefix }),
      };
      let target = created.current;
      if (!target) {
        target = data(
          await client.workspace(workspace.id).POST("/api/v1/connections", {
            body: {
              type: provider!.type,
              name,
              config,
              auth: "account",
              connector_provider_id: providerId,
            },
          }),
        );
        created.current = target;
      } else {
        const current = data(
          await client
            .workspace(target.workspace_id)
            .GET("/api/v1/connections/{connection_id}", {
              params: { path: { connection_id: target.id } },
            }),
        );
        // Setup belongs to the configuration; an unchanged setup keeps the current account.
        target = data(
          await client
            .workspace(current.workspace_id)
            .PATCH("/api/v1/connections/{connection_id}", {
              params: { path: { connection_id: current.id } },
              headers: ifMatch(rowTag(current)),
              body: {
                config: { ...config, tool_prefix: current.config.tool_prefix },
              },
            }),
        );
        created.current = target;
      }
      if (!connection) {
        const store = subscriptionStore(
          auth.data!.user.value.id,
          workspace.id,
          target.id,
        );
        // Storage failure must stop navigation, so selected subscriptions cannot silently disappear.
        if (subscriptions.length)
          store.write(subscriptionPlan(target.id, subscriptions));
        else store.clear();
      }
      return startBrowserAuthorization(client, target, basePath);
    },
    onSettled: () => {
      void cache.invalidateQueries({ queryKey: ["connections"] });
    },
  });
  // Composio auth configs created after this form opened appear on refresh.
  const refresh = (
    <Button
      type="button"
      variant="outline"
      loading={definition.isFetching}
      disabled={launch.isPending}
      onClick={() => void definition.refetch()}
    >
      {t("Refresh configurations")}
    </Button>
  );
  return (
    <div className={styles.stack}>
      <p className="text-xs leading-relaxed text-muted-foreground">
        {t(
          connection?.authorization_pending
            ? connection.status === "ready"
              ? "This connection remains usable while you complete the new authorization. Starting again replaces the previous request."
              : "Complete authorization on the provider's page. Starting again replaces the previous request."
            : "Authorize the external account with your provider.",
        )}
      </p>
      {definition.isPending ? (
        <Loading variant="form" rows={3} />
      ) : definition.error ? (
        <ErrorNotice
          error={definition.error}
          description={t(
            "The provider could not describe this application. Check the provider's credentials, then reload.",
          )}
          retry={() => void definition.refetch()}
        />
      ) : (
        <form
          className={styles.form}
          onSubmit={(event) => {
            event.preventDefault();
            if (validToolPrefix(toolPrefix)) launch.mutate();
          }}
        >
          {!connection && (
            <FormField label={t("Connection name")}>
              <Input
                required
                value={name}
                disabled={!!created.current || launch.isPending}
                maxLength={128}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
          )}
          {!connection && (
            <ToolPrefixField
              value={toolPrefix}
              onChange={setToolPrefix}
              disabled={!!created.current || launch.isPending}
            />
          )}
          {!definition.data.unavailable_reason && (
            <>
              <fieldset disabled={launch.isPending}>
                <AuthorizationFields
                  schema={definition.data.setup_schema}
                  value={setup}
                  onChange={setSetup}
                />
              </fieldset>
              {catalog.isPending ? (
                <Loading variant="list" rows={3} />
              ) : catalog.error ? (
                <ErrorNotice
                  error={catalog.error}
                  retry={() => void catalog.refetch()}
                />
              ) : (
                <ConnectorToolPicker
                  catalog={catalog.data.items}
                  value={tools}
                  disabled={launch.isPending}
                  onChange={setPicked}
                />
              )}
              {!connection && (
                <EventPicker
                  providerId={providerId}
                  app={app}
                  value={events}
                  onChange={setEvents}
                  disabled={launch.isPending}
                />
              )}
            </>
          )}
          <ErrorNotice error={launch.error} />
          {children}
          {definition.data.unavailable_reason ? (
            <div className={local.unavailable}>
              <p role="status">{t(definition.data.unavailable_reason)}</p>
              {refresh}
            </div>
          ) : (
            <FormActions
              pending={launch.isPending}
              leading={refresh}
              label={t(
                connection?.authorization_pending
                  ? "Restart authorization"
                  : connection?.status === "ready" ||
                      connection?.status === "reauthorization_required"
                    ? "Reauthorize"
                    : created.current
                      ? "Authorize connection"
                      : "Connect",
              )}
            />
          )}
        </form>
      )}
      {(definition.isPending || definition.error) && children}
    </div>
  );
}
