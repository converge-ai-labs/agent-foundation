import { formatDurationHuman } from "../../shared/quantity";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { data, ifMatch, type Schema } from "../../shared/api";
import { ErrorNotice, Timestamp } from "../../shared/feedback";
import styles from "./environments.module.css";
import { Fact } from "./fact";
import { idleLimit, IdleTimerFields, ReclamationFields } from "./idle-policy";
import {
  idleDraft,
  idlePolicy,
  reclamationDraft,
  reclamationPolicy,
} from "./idle-policy-data";

export function EnvironmentPolicy({
  environment,
  inherited,
  capabilities,
  etag,
  writable,
}: {
  environment: Schema["EnvironmentView"];
  inherited?: Schema["TemplateConfig"];
  capabilities?: Pick<
    Schema["ProviderType"],
    "supports_stop" | "supports_destroy"
  >;
  etag?: string;
  writable: boolean;
}) {
  const client = useClient();
  const cache = useQueryClient();
  const { t, i18n } = useTranslation();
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
  const unchanged = reclamation
    ? JSON.stringify(reclaim) ===
      JSON.stringify(reclamationDraft(reclamation ?? undefined))
    : !inherits && JSON.stringify(timers) === JSON.stringify(idleDraft(policy));
  return (
    <section className={styles.factGroup}>
      <div className={styles.factGroupHeader}>
        <h3>{t("Effective retention policy")}</h3>
        {managed && editable && !editing && (
          <div className={styles.factGroupActions}>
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
            <Button
              size="sm"
              type="button"
              variant="ghost"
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
          </div>
        )}
      </div>
      {!managed ? (
        <p className={styles.panelNote}>
          {t(
            "Externally owned: the Service never stops or deletes this environment automatically.",
          )}
        </p>
      ) : editing ? (
        <form
          className={styles.inlineEditor}
          onSubmit={(event) => {
            event.preventDefault();
            if (!editable || save.isPending || unchanged) return;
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
              stacked
            />
          ) : (
            <IdleTimerFields
              value={timers}
              onChange={setTimers}
              capabilities={capabilities}
              readOnly={save.isPending}
              stacked
            />
          )}
          <ErrorNotice error={save.error} />
          <div className={styles.inlineEditorActions}>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={save.isPending}
              onClick={() => {
                save.reset();
                setEditing(false);
              }}
            >
              {t("Cancel")}
            </Button>
            <Button
              type="submit"
              size="sm"
              variant="outline"
              loading={save.isPending}
              disabled={!editable || unchanged}
            >
              {t("Save changes")}
            </Button>
          </div>
        </form>
      ) : (
        <>
          {reclamation ? (
            <dl className={styles.facts}>
              <Fact label={t("Delete after idle")}>
                {idleLimit(
                  reclamation.idle_delete_seconds,
                  t,
                  i18n?.resolvedLanguage,
                )}
              </Fact>
              <Fact label={t("Preparation time limit")}>
                {formatDurationHuman(
                  reclamation.preparation_seconds ?? 600,
                  "seconds",
                  t,
                  i18n?.resolvedLanguage,
                )}
              </Fact>
              <Fact label={t("Failed instance retention")}>
                {formatDurationHuman(
                  reclamation.failed_retention_seconds ?? 3600,
                  "seconds",
                  t,
                  i18n?.resolvedLanguage,
                )}
              </Fact>
              {environment.preparation_deadline && (
                <Fact label={t("Preparation deadline")}>
                  <Timestamp value={environment.preparation_deadline} />
                </Fact>
              )}
            </dl>
          ) : (
            <dl className={styles.facts}>
              {environment.template_id && (
                <Fact label={t("Policy")}>
                  {inherits
                    ? t("Inherits from template")
                    : t("Custom override")}
                </Fact>
              )}
              <Fact label={t("Stop after idle")}>
                {idleLimit(
                  policy?.stop_after_seconds,
                  t,
                  i18n?.resolvedLanguage,
                )}
              </Fact>
              <Fact label={t("Delete after idle")}>
                {idleLimit(
                  policy?.delete_after_seconds,
                  t,
                  i18n?.resolvedLanguage,
                )}
              </Fact>
            </dl>
          )}
          <p className={styles.panelNote}>
            {t(
              "Idle time starts when no runs actively use this environment. Stopping does not reset the deletion timer.",
            )}
          </p>
          <ErrorNotice error={save.error} />
        </>
      )}
    </section>
  );
}
