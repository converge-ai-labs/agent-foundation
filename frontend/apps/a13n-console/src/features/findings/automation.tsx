import {
  Button,
  Checkbox,
  ChoiceField,
  FormField,
  Label,
  ModalFrame,
  SearchPicker,
} from "a13n-ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import {
  commandHeaders,
  data,
  ifMatch,
  representation,
  rowTag,
  type Schema,
} from "../../shared/api";
import { useMountedModal } from "../../shared/dialogs";
import { ErrorNotice, StatePill, Timestamp } from "../../shared/feedback";
import { FormSection, SwitchField, TextAreaField } from "../../shared/forms";
import { useIdempotency } from "../../shared/idempotency";
import { ApiError } from "../../service-client";
import { rules, runPath, runStatusLabels, useFindingAgents } from "./shared";
import styles from "./findings.module.css";

const cadences = {
  3600: "Every hour",
  21600: "Every 6 hours",
  86400: "Every day",
  604800: "Every week",
} as const;
const outcomes = {
  no_new_runs: "No new runs to analyze",
  trace_unavailable: "Trace queries are unavailable",
  authority_invalid: "Save the policy again with an authorized account",
  admission_failed: "The analysis could not start",
} as const;

export function AutomaticAnalysis({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation(),
    client = useClient(),
    cache = useQueryClient();
  const { workspace, basePath } = useWorkspace();
  const [open, setOpen] = useState(false);
  const [commandOutcome, setCommandOutcome] =
    useState<Schema["AutomationDispatch"]["outcome"]>();
  const command = useIdempotency();
  const config = useQuery({
    queryKey: ["finding-automation", workspace.id],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/finding-automation", { signal })
        .then(representation),
  });
  const policy = config.data?.value;
  const status = useQuery({
    queryKey: ["finding-automation-status", workspace.id],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/finding-automation/status", { signal })
        .then(data),
    enabled: !!config.data,
    refetchInterval: (query) => {
      const run = query.state.data?.last_analysis;
      return run && ["accepted", "running"].includes(run.run_status)
        ? 3000
        : policy?.enabled
          ? 15000
          : false;
    },
  });
  const latest = status.data?.last_analysis;
  const active =
    !!latest && ["accepted", "running"].includes(latest.run_status);
  const progress = latest
    ? `${latest.id}:${latest.run_status}:${latest.finding_count}:${latest.recurrence_count}:${latest.cited_trace_count}`
    : status.data
      ? ""
      : undefined;
  const previous = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (progress === undefined) return;
    const changed =
      previous.current !== undefined && previous.current !== progress;
    previous.current = progress;
    if (!changed) return;
    void cache.invalidateQueries({
      queryKey: ["finding-analyses", workspace.id],
    });
    void cache.invalidateQueries({ queryKey: ["findings", workspace.id] });
  }, [cache, progress, workspace.id]);
  const run = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .POST("/api/v1/finding-automation/run", {
          params: { header: commandHeaders(command.forBody(null)) },
        })
        .then(data),
    onSuccess: (result) => {
      command.reset();
      setCommandOutcome(result.outcome);
      void status.refetch();
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status < 500) command.reset();
      void status.refetch();
    },
  });
  const outcome = status.data?.last_dispatch_outcome ?? commandOutcome;
  const details = [
    status.data?.next_due_at && policy?.enabled ? (
      <span key="next">
        {t("Next check")}: <Timestamp value={status.data.next_due_at} />
      </span>
    ) : null,
    policy?.enabled && status.data?.watermark ? (
      <span key="coverage">
        {t("Last covered")}:{" "}
        <Timestamp value={status.data.watermark} relative />
      </span>
    ) : null,
    latest ? (
      <Link key="run" className={styles.link} to={runPath(basePath, latest)}>
        {active ? t("Active analysis run") : t("Latest analysis run")}:{" "}
        {t(runStatusLabels[latest.run_status] ?? latest.run_status)}
      </Link>
    ) : null,
    !active && outcome && outcome !== "admitted" ? (
      <span key="outcome" role="status">
        {t(outcomes[outcome])}
      </span>
    ) : null,
  ].filter((detail) => detail !== null);
  return (
    <>
      <section
        aria-label={t("Automatic analysis")}
        className={styles.automationBar}
      >
        <div className={styles.automationMeta}>
          <div className={styles.automationLine}>
            <strong>{t("Automatic analysis")}</strong>
            {policy && (
              <StatePill
                state={policy.enabled ? "active" : "disabled"}
                label={policy.enabled ? t("On") : t("Off")}
              />
            )}
            {policy?.enabled && (
              <span>{t(cadences[policy.cadence_seconds ?? 86400])}</span>
            )}
          </div>
          {details.length > 0 && (
            <div className={styles.automationDetails}>
              {details.map((detail, index) => (
                <span key={detail.key} className={styles.automationDetail}>
                  {index > 0 && (
                    <span
                      className={styles.automationSeparator}
                      aria-hidden="true"
                    >
                      ·
                    </span>
                  )}
                  {detail}
                </span>
              ))}
            </div>
          )}
        </div>
        {canEdit && policy && (
          <div className={styles.automationActions}>
            <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
              {t("Configure")}
            </Button>
            {policy.enabled && (
              <Button
                size="sm"
                variant="outline"
                disabled={active || run.isPending}
                onClick={() => run.mutate()}
              >
                {t("Run now")}
              </Button>
            )}
          </div>
        )}
      </section>
      <ErrorNotice
        error={config.error ?? status.error ?? run.error}
        retry={
          config.error
            ? () => void config.refetch()
            : status.error
              ? () => void status.refetch()
              : undefined
        }
      />
      {open && config.data && (
        <AutomationDialog
          initial={config.data.value}
          etag={config.data.etag}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function AutomationDialog({
  initial,
  etag,
  onClose,
}: {
  initial: Schema["AutomationConfig"];
  etag?: string;
  onClose: () => void;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    cache = useQueryClient();
  const { workspace } = useWorkspace();
  const { close, modalProps } = useMountedModal(onClose);
  const agents = useFindingAgents();
  const formId = useId();
  const [savedETag] = useState(etag ?? rowTag(initial));
  const { id: _id, version: _version, ...saved } = initial;
  const [body, setBody] = useState<Schema["AutomationPolicy"]>(saved);
  const save = useMutation({
    mutationFn: () =>
      client
        .workspace(workspace.id)
        .PUT("/api/v1/finding-automation", {
          body,
          params: { header: ifMatch(savedETag) },
        })
        .then(representation),
    onSuccess: (value) => {
      cache.setQueryData(["finding-automation", workspace.id], value);
      void cache.invalidateQueries({
        queryKey: ["finding-automation-status", workspace.id],
      });
      close();
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 412)
        void cache.invalidateQueries({
          queryKey: ["finding-automation", workspace.id],
        });
    },
  });
  const conflict = save.error instanceof ApiError && save.error.status === 412;
  const options = [
    { value: "all", label: t("All agents") },
    ...(agents.data ?? [])
      .filter((item) => item.preset_kind !== "finding")
      .map(({ id, name }) => ({ value: id, label: name })),
  ];
  return (
    <ModalFrame
      {...modalProps}
      title={t("Configure automatic analysis")}
      closeLabel={t("Close")}
      description={t("No analysis starts when there are no new runs.")}
      footer={
        <>
          <Button variant="outline" onClick={close} disabled={save.isPending}>
            {t("Cancel")}
          </Button>
          <Button
            type="submit"
            form={formId}
            disabled={save.isPending || conflict || !body.presets?.length}
          >
            {t("Save")}
          </Button>
        </>
      }
    >
      <form
        className={styles.form}
        id={formId}
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <ErrorNotice error={save.error ?? agents.error} />
        {conflict && (
          <p role="status">
            {t(
              "The policy changed. Close and reopen this dialog to use the latest settings.",
            )}
          </p>
        )}
        <fieldset className={styles.automationFields} disabled={save.isPending}>
          <FormSection>
            <div className={styles.scopeRows}>
              <SwitchField
                label={t("Enable automatic analysis")}
                description={t("Check for newly finished runs on a schedule.")}
                checked={!!body.enabled}
                onCheckedChange={(enabled) => setBody({ ...body, enabled })}
                disabled={save.isPending}
              />
              <ChoiceField
                label={t("Cadence")}
                value={String(body.cadence_seconds ?? 86400)}
                options={Object.entries(cadences).map(([value, label]) => ({
                  value,
                  label: t(label),
                }))}
                onValueChange={(value) =>
                  setBody({
                    ...body,
                    cadence_seconds: Number(value) as keyof typeof cadences,
                  })
                }
                disabled={save.isPending}
              />
              <FormField label={t("Agent scope")} disabled={save.isPending}>
                <SearchPicker
                  label={t("Agent scope")}
                  placeholder={t("Select agent")}
                  emptyMessage={t("No matching agents")}
                  value={body.agent_id ?? "all"}
                  groups={[{ label: t("Agents"), options }]}
                  onValueChange={(value) =>
                    setBody({
                      ...body,
                      agent_id: value === "all" ? null : value,
                    })
                  }
                />
              </FormField>
              <SwitchField
                label={t("Reopen confirmed findings")}
                description={t(
                  "Automatically reopen closed, confirmed findings when newer runs reproduce the same issue.",
                )}
                checked={body.auto_reopen ?? true}
                onCheckedChange={(auto_reopen) =>
                  setBody({ ...body, auto_reopen })
                }
                disabled={save.isPending}
              />
            </div>
          </FormSection>
          <fieldset className={styles.rules}>
            <legend>{t("Checks")}</legend>
            <div className={styles.ruleList}>
              {rules.map((rule) => (
                <Label key={rule.key} className={styles.rule}>
                  <Checkbox
                    checked={body.presets?.includes(rule.key) ?? false}
                    onCheckedChange={(checked) =>
                      setBody({
                        ...body,
                        presets: checked
                          ? [...(body.presets ?? []), rule.key]
                          : body.presets?.filter((key) => key !== rule.key),
                      })
                    }
                  />
                  <span>
                    {t(rule.label)}
                    <span className={styles.hint}>{t(rule.description)}</span>
                  </span>
                </Label>
              ))}
            </div>
          </fieldset>
          <TextAreaField
            label={t("Investigation instructions")}
            hint={t("Optional. Applies to every automatic check.")}
            value={body.instructions ?? ""}
            onChange={(instructions) => setBody({ ...body, instructions })}
            rows={3}
            maxLength={8192}
          />
        </fieldset>
      </form>
    </ModalFrame>
  );
}
