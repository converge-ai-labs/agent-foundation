import { useQuery } from "@tanstack/react-query";
import { Checkbox, FormField, Input, Label } from "a13n-ui";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data, type Schema } from "../../shared/api";
import { ErrorNotice, Loading } from "../../shared/feedback";
import {
  SchemaFields,
  jsonObject,
  validateSettings,
  withSchemaValues,
} from "../../shared/forms";
import {
  EventTargetFields,
  eventTarget,
  eventTargetDraft,
  validEventTarget,
  type EventTargetDraft,
} from "./event-target";
import { EventWebhook, useEventWebhook } from "./event-webhook";
import type { EventDraft } from "./event-drafts";
import styles from "./events.module.css";

export type EventSelection = {
  definition: Schema["EventType"];
  name: string;
  parameters: Record<string, unknown>;
  target: EventTargetDraft;
};
export function selectedEvents(
  value: EventSelection[],
  t: (key: string) => string,
): EventDraft[] {
  return value.map(({ definition, name, parameters, target }) => {
    if (!validEventTarget(target))
      throw new Error(t("Complete the event destination."));
    const configured = withSchemaValues(definition.config_schema, parameters);
    validateSettings(definition.config_schema, configured);
    return {
      name: name.trim() || definition.name,
      event_type: definition.key,
      parameters: jsonObject(JSON.stringify(configured)),
      target: eventTarget(target),
    };
  });
}
export function EventPicker({
  providerId,
  app,
  value,
  onChange,
  disabled,
}: {
  providerId: string;
  app: string;
  value: EventSelection[];
  onChange: (value: EventSelection[]) => void;
  disabled: boolean;
}) {
  const client = useClient(),
    { workspace, can } = useWorkspace(),
    { t } = useTranslation();
  const webhook = useEventWebhook(providerId, value.length > 0);
  const definitions = useQuery({
    queryKey: ["connector-event-types", workspace.id, providerId, app],
    enabled: can("run"),
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET(
          "/api/v1/connector-providers/{provider_id}/apps/{app}/event-types",
          {
            params: { path: { provider_id: providerId, app } },
            signal,
          },
        )
        .then(data),
  });
  const update = (key: string, patch: Partial<EventSelection>) =>
    onChange(
      value.map((item) =>
        item.definition.key === key ? { ...item, ...patch } : item,
      ),
    );
  return (
    <section aria-label={t("Events")} className={styles.stack}>
      <div>
        <h3>{t("Events")}</h3>
        <p className={styles.note}>
          {t(
            "Choose events to subscribe to after authorization. Tools are optional.",
          )}
        </p>
      </div>
      {!can("run") ? (
        <p>{t("Run permission is required to discover event types.")}</p>
      ) : definitions.isPending ? (
        <Loading variant="list" rows={2} />
      ) : definitions.error ? (
        <ErrorNotice
          error={definitions.error}
          retry={() => void definitions.refetch()}
        />
      ) : (
        <div className={styles.eventChoices}>
          {!definitions.data.items.length && (
            <p className={styles.note}>{t("No event types available.")}</p>
          )}
          {definitions.data.items.map((definition) => {
            const selected = value.find(
              (item) => item.definition.key === definition.key,
            );
            return (
              <div className={styles.eventChoice} key={definition.key}>
                <Label className={styles.eventLabel}>
                  <Checkbox
                    checked={!!selected}
                    disabled={disabled}
                    onCheckedChange={(checked) =>
                      onChange(
                        checked
                          ? [
                              ...value,
                              {
                                definition,
                                name: definition.name,
                                parameters: {},
                                target: eventTargetDraft(),
                              },
                            ]
                          : value.filter(
                              (item) => item.definition.key !== definition.key,
                            ),
                      )
                    }
                  />
                  <span>{definition.name}</span>
                </Label>
                <p className={styles.note}>{definition.description}</p>
                {selected && (
                  <fieldset disabled={disabled} className={styles.stack}>
                    {definition.instructions && (
                      <p className={styles.note}>{definition.instructions}</p>
                    )}
                    {definition.requires_provider_setup && (
                      <p className={styles.note}>
                        {t(
                          "Complete the event setup in the provider before enabling this subscription.",
                        )}
                      </p>
                    )}
                    <FormField label={t("Subscription name")}>
                      <Input
                        maxLength={128}
                        value={selected.name}
                        onChange={(event) =>
                          update(definition.key, { name: event.target.value })
                        }
                      />
                    </FormField>
                    <SchemaFields
                      schema={definition.config_schema}
                      value={selected.parameters}
                      onChange={(parameters) =>
                        update(definition.key, { parameters })
                      }
                    />
                    <EventTargetFields
                      value={selected.target}
                      onChange={(target) => update(definition.key, { target })}
                    />
                  </fieldset>
                )}
              </div>
            );
          })}
        </div>
      )}
      {!!value.length && (
        <div className={styles.stack}>
          <p className={styles.note}>
            {t(
              "Selected events are saved in this tab for 24 hours while you authorize. Failed subscriptions can be retried without reconnecting.",
            )}
          </p>
          {webhook.data?.configured ? (
            <p className={styles.note}>
              {t("The provider callback is configured.")}
            </p>
          ) : (
            <EventWebhook providerId={providerId} />
          )}
        </div>
      )}
    </section>
  );
}
