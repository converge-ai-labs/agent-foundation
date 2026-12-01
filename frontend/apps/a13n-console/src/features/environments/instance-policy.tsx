import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import type { TFunction } from "i18next";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { data, ifMatch, type Schema } from "../../shared/api";
import { ErrorNotice, Timestamp } from "../../shared/feedback";
import { FormActions } from "../../shared/forms";
import sharedStyles from "../../shared/shared.module.css";
import styles from "./environments.module.css";
import { Fact } from "./fact";
import {
  idleDraft,
  idlePolicy,
  IdleTimerFields,
  reclamationDraft,
  reclamationPolicy,
  ReclamationFields,
} from "./idle-policy";

/** An idle limit in the largest whole unit: 1800 seconds reads as 30 minutes. */
function idleLimit(seconds: number | null | undefined, t: TFunction) {
  if (seconds == null) return t("Disabled");
  if (seconds % 86400 === 0)
    return t("{{count}} days", { count: seconds / 86400 });
  if (seconds % 3600 === 0)
    return t("{{count}} hours", { count: seconds / 3600 });
  if (seconds % 60 === 0)
    return t("{{count}} minutes", { count: seconds / 60 });
  return t("{{count}} seconds", { count: seconds });
}

export function EnvironmentPolicy({
  environment,
  inherited,
  capabilities,
  etag,
  writable,
}: {
  environment: Schema["EnvironmentView"];
  inherited?: Schema["TemplateConfig"];
  capabilities?: Schema["ProviderType"];
  etag?: string;
  writable: boolean;
}) {
  const client = useClient();
  const cache = useQueryClient();
  const { t } = useTranslation();
  const managed = environment.kind === "managed";
  const reclamation = environment.reclamation;
  const policy = environment.idle_policy ?? inherited;
  const inherits =
    !!environment.template_id && !reclamation && !environment.idle_policy;
  const editable =
    writable &&
    !!etag &&
    environment.status !== "deleted" &&
    environment.status !== "deleting" &&
    (!reclamation || !["creating", "starting"].includes(environment.status));
  const [editing, setEditing] = useState(false);
  const [timers, setTimers] = useState(() => idleDraft(policy));
  const [reclaim, setReclaim] = useState(() =>
    reclamationDraft(reclamation ?? undefined),
  );
  const save = useMutation({
    mutationFn: (body: Schema["EnvironmentUpdate"]) =>
      client
        .workspace(environment.workspace_id)
        .PATCH("/api/v1/environments/{environment_id}", {
          params: { path: { environment_id: environment.id } },
          headers: ifMatch(etag),
          body,
        })
        .then(data),
    onSuccess: async () => {
      await Promise.all([
        cache.invalidateQueries({ queryKey: ["environment", environment.id] }),
        cache.invalidateQueries({ queryKey: ["environments"] }),
      ]);
      setEditing(false);
    },
  });
  if (managed && !reclamation && !policy) return null;
  return (
    <section className={styles.factGroup}>
      <h3>{t("Effective retention policy")}</h3>
      {inherits && (
        <p className={styles.panelNote}>{t("Inherits from template")}</p>
      )}
      {!managed ? (
        <p className={styles.panelNote}>
          {t(
            "Externally owned: the Service never stops or deletes this environment automatically.",
          )}
        </p>
      ) : reclamation ? (
        <dl className={styles.facts}>
          <Fact label={t("Delete after idle")}>
            {idleLimit(reclamation.idle_delete_seconds, t)}
          </Fact>
          <Fact label={t("Preparation deadline (seconds)")}>
            {reclamation.preparation_seconds}
          </Fact>
          <Fact label={t("Failed instance retention (seconds)")}>
            {reclamation.failed_retention_seconds}
          </Fact>
          {environment.preparation_deadline && (
            <Fact label={t("Preparation deadline")}>
              <Timestamp value={environment.preparation_deadline} />
            </Fact>
          )}
        </dl>
      ) : (
        <dl className={styles.facts}>
          <Fact label={t("Stop after idle")}>
            {idleLimit(policy?.stop_after_seconds, t)}
          </Fact>
          <Fact label={t("Delete after idle")}>
            {idleLimit(policy?.delete_after_seconds, t)}
          </Fact>
        </dl>
      )}
      {managed && (
        <p className={styles.panelNote}>
          {t(
            "Idle time starts when no runs actively use this environment. Stopping does not reset the deletion timer.",
          )}
        </p>
      )}
      {managed && editable && !editing && (
        <div className="flex flex-wrap gap-2">
          <Button
            size="sm"
            type="button"
            variant="outline"
            disabled={save.isPending}
            onClick={() => {
              save.reset();
              setTimers(idleDraft(policy));
              setReclaim(reclamationDraft(reclamation ?? undefined));
              setEditing(true);
            }}
          >
            {t(inherits ? "Customize" : "Edit")}
          </Button>
          {environment.template_id && environment.idle_policy && (
            <Button
              size="sm"
              type="button"
              variant="ghost"
              disabled={save.isPending}
              onClick={() => save.mutate({ idle_policy: null })}
            >
              {t("Reset to template")}
            </Button>
          )}
        </div>
      )}
      {editing && (
        <form
          className={sharedStyles.form}
          onSubmit={(event) => {
            event.preventDefault();
            if (!editable || save.isPending) return;
            save.mutate(
              reclamation
                ? { reclamation: reclamationPolicy(reclaim) }
                : { idle_policy: idlePolicy(timers) },
            );
          }}
        >
          {reclamation ? (
            <ReclamationFields
              value={reclaim}
              onChange={setReclaim}
              readOnly={save.isPending}
            />
          ) : (
            <IdleTimerFields
              value={timers}
              onChange={setTimers}
              capabilities={capabilities}
              readOnly={save.isPending}
            />
          )}
          <FormActions
            pending={save.isPending}
            disabled={!editable}
            onCancel={() => {
              save.reset();
              setEditing(false);
            }}
            label={t("Save changes")}
          />
        </form>
      )}
      <ErrorNotice error={save.error} />
    </section>
  );
}
