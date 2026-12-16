import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ChoiceField,
  FormField,
  Input,
  ModalFrame,
  SearchPicker,
  SettingsRow,
  Switch,
} from "a13n-ui";
import { useId, useState, type ComponentProps } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { allPages, data, ifMatch, rowTag, type Schema } from "../../shared/api";
import { ConflictNotice } from "../../shared/dialogs";
import { ErrorNotice } from "../../shared/feedback";
import { FormSection } from "../../shared/forms";
import shared from "../../shared/shared.module.css";
import { TimeZonePicker } from "../schedules/timing";
import {
  budgetKey,
  type Budget,
  type BudgetFilters,
  type BudgetScope,
} from "./budget-queries";

export type BudgetSeed = BudgetFilters & {
  period?: Budget["period"];
  metric?: Budget["metric"];
};

export function validLimit(value: string, metric: Budget["metric"]) {
  const valid =
    metric === "tokens"
      ? /^\d{1,14}$/
      : /^(?:\d{1,14}(?:\.\d{0,6})?|\.\d{1,6})$/;
  return valid.test(value) && Number(value) > 0;
}

function formatLimitInput(value: string, metric: Budget["metric"]) {
  if (metric === "tokens") return value.split(".")[0]!;
  return value.includes(".")
    ? value.replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1")
    : value;
}

function initialDraft(budget: Budget | undefined, seed: BudgetSeed) {
  return {
    scope: budget?.scope ?? seed.scope ?? "workspace",
    target:
      budget?.agent_id ??
      budget?.principal_id ??
      seed.agent_id ??
      seed.principal_id ??
      "",
    metric: budget?.metric ?? seed.metric ?? "usd",
    limit: budget ? formatLimitInput(budget.limit_amount, budget.metric) : "",
    period: budget?.period ?? seed.period ?? "month",
    timezone:
      budget?.timezone ??
      Intl.DateTimeFormat().resolvedOptions().timeZone ??
      "UTC",
    resetDay: budget?.reset_day ?? 1,
    resetHour: budget?.reset_hour ?? 0,
    warning: budget ? (budget.warning_percent?.toString() ?? "") : "80",
    mode: budget?.mode ?? "notify",
    enabled: budget?.enabled ?? true,
  };
}

export function BudgetDialog({
  budget,
  seed = {},
  onClose,
  finalFocus,
}: {
  budget?: Budget;
  seed?: BudgetSeed;
  onClose: () => void;
  finalFocus?: ComponentProps<typeof ModalFrame>["finalFocus"];
}) {
  const { t } = useTranslation(),
    { workspace } = useWorkspace(),
    client = useClient(),
    cache = useQueryClient();
  const formId = useId();
  const [draft, setDraft] = useState(() => initialDraft(budget, seed));
  const [version, setVersion] = useState(() =>
    budget ? rowTag(budget) : undefined,
  );
  const [submitted, setSubmitted] = useState(false);
  const [reloading, setReloading] = useState(false);
  const [reloadError, setReloadError] = useState<unknown>();
  const targetLocked = Boolean(
    budget || seed.agent_id || seed.principal_id || seed.period,
  );
  const http = client.workspace(workspace.id);
  const targetOptions = useQuery({
    enabled: !targetLocked && draft.scope !== "workspace",
    queryKey: [...budgetKey(workspace.id), "targets", draft.scope],
    queryFn: async ({ signal }) =>
      draft.scope === "agent"
        ? (
            await allPages((cursor) =>
              http
                .GET("/api/v1/agents", {
                  params: { query: { cursor, limit: 100 } },
                  signal,
                })
                .then(data),
            )
          )
            .filter((row) => !row.archived_at)
            .map((row) => ({ value: row.id, label: row.name }))
        : (
            await allPages((cursor) =>
              client.http
                .GET("/api/v1/workspaces/{workspace_id}/service-accounts", {
                  params: {
                    path: { workspace_id: workspace.id },
                    query: { cursor, limit: 100 },
                  },
                  signal,
                })
                .then(data),
            )
          )
            .filter((row) => row.status === "active")
            .map((row) => ({ value: row.id, label: row.name })),
  });
  const pinned = useQuery({
    enabled: !budget && Boolean(seed.agent_id || seed.principal_id),
    queryKey: [
      ...budgetKey(workspace.id),
      "target",
      seed.agent_id,
      seed.principal_id,
    ],
    queryFn: async ({ signal }) =>
      seed.agent_id
        ? http
            .GET("/api/v1/agents/{agent_id}", {
              params: { path: { agent_id: seed.agent_id } },
              signal,
            })
            .then(data)
        : client.http
            .GET(
              "/api/v1/workspaces/{workspace_id}/service-accounts/{account_id}",
              {
                params: {
                  path: {
                    workspace_id: workspace.id,
                    account_id: seed.principal_id!,
                  },
                },
                signal,
              },
            )
            .then(data),
  });
  const mutation = useMutation({
    mutationFn: async () => {
      const policy = {
        limit_amount: draft.limit.trim(),
        period: draft.period,
        timezone: draft.timezone,
        reset_day: draft.period === "month" ? draft.resetDay : null,
        reset_hour: draft.resetHour,
        warning_percent: draft.warning ? Number(draft.warning) : null,
        mode: draft.mode,
        enabled: draft.enabled,
      } satisfies Schema["BudgetUpdate"];
      if (budget && version) {
        return http
          .PATCH("/api/v1/budgets/{budget_id}", {
            params: { path: { budget_id: budget.id } },
            headers: ifMatch(version),
            body: policy,
          })
          .then(data);
      }
      return http
        .POST("/api/v1/budgets", {
          body: {
            ...policy,
            scope: draft.scope,
            metric: draft.metric,
            agent_id: draft.scope === "agent" ? draft.target : null,
            principal_id:
              draft.scope === "service_account" ? draft.target : null,
          },
        })
        .then(data);
    },
    onSuccess: () => {
      void cache.invalidateQueries({ queryKey: budgetKey(workspace.id) });
      onClose();
    },
  });
  const conflict =
    mutation.error instanceof ApiError && mutation.error.status === 412;
  const uncertain =
    mutation.isError &&
    (!(mutation.error instanceof ApiError) || mutation.error.status >= 500);
  async function reload() {
    if (!budget) return;
    setReloadError(undefined);
    setReloading(true);
    try {
      const latest = data(
        await http.GET("/api/v1/budgets/{budget_id}", {
          params: { path: { budget_id: budget.id } },
        }),
      );
      setVersion(rowTag(latest));
      mutation.reset();
    } catch (error) {
      setReloadError(error);
    } finally {
      setReloading(false);
    }
  }
  const limitOk = validLimit(draft.limit.trim(), draft.metric);
  const targetOk = draft.scope === "workspace" || Boolean(draft.target);
  const warningOk =
    !draft.warning ||
    (/^\d{1,2}$/.test(draft.warning) &&
      +draft.warning >= 1 &&
      +draft.warning <= 99);
  const targetLabel =
    draft.scope === "agent" ? t("Agent") : t("Service account");
  const patch = (change: Partial<typeof draft>) =>
    setDraft((current) => ({ ...current, ...change }));

  return (
    <ModalFrame
      size="lg"
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      finalFocus={finalFocus}
      title={budget ? t("Edit budget") : t("New budget")}
      closeLabel={t("Close")}
      description={t(
        "Set a recurring usage limit and choose what happens when it is reached.",
      )}
      footer={
        <>
          <Button variant="outline" type="button" onClick={onClose}>
            {t("Cancel")}
          </Button>
          <Button
            form={formId}
            type="submit"
            loading={mutation.isPending}
            disabled={conflict || uncertain || reloading}
          >
            {budget ? t("Save changes") : t("Create budget")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        className={shared.form}
        onSubmit={(event) => {
          event.preventDefault();
          setSubmitted(true);
          if (
            limitOk &&
            targetOk &&
            warningOk &&
            !conflict &&
            !uncertain &&
            !mutation.isPending
          )
            mutation.mutate();
        }}
      >
        <FormSection>
          <ChoiceField
            label={t("Scope")}
            options={[
              { value: "workspace", label: t("Workspace") },
              { value: "agent", label: t("Agent") },
              { value: "service_account", label: t("Service account") },
            ]}
            value={draft.scope}
            readOnly={targetLocked}
            onValueChange={(scope) =>
              patch({ scope: scope as BudgetScope, target: "" })
            }
          />
          {draft.scope !== "workspace" &&
            (targetLocked ? (
              <FormField label={targetLabel} readOnly>
                <Input
                  value={
                    budget?.target_name ?? pinned.data?.name ?? draft.target
                  }
                />
              </FormField>
            ) : (
              <FormField
                label={targetLabel}
                error={
                  submitted && !targetOk
                    ? t("Choose a budget target.")
                    : undefined
                }
              >
                <SearchPicker
                  label={targetLabel}
                  placeholder={
                    draft.scope === "agent"
                      ? t("Search agents")
                      : t("Search service accounts")
                  }
                  emptyMessage={t("No available resources")}
                  searchThreshold={-1}
                  groups={[
                    { label: targetLabel, options: targetOptions.data ?? [] },
                  ]}
                  value={draft.target}
                  onValueChange={(target) => patch({ target })}
                />
              </FormField>
            ))}
          <ChoiceField
            label={t("Metric")}
            value={draft.metric}
            readOnly={Boolean(budget)}
            options={[
              { value: "usd", label: t("USD ($)") },
              { value: "tokens", label: t("Tokens") },
            ]}
            onValueChange={(metric) =>
              patch({ metric: metric as Budget["metric"] })
            }
          />
          <FormField
            label={t("Limit amount")}
            error={
              submitted && !limitOk
                ? draft.metric === "usd"
                  ? t("Enter a positive USD amount with up to six decimals.")
                  : t("Enter a positive whole number of tokens.")
                : undefined
            }
          >
            <Input
              inputMode={draft.metric === "usd" ? "decimal" : "numeric"}
              placeholder={draft.metric === "usd" ? "50.00" : "1000000"}
              value={draft.limit}
              onChange={(e) => patch({ limit: e.target.value })}
            />
          </FormField>
        </FormSection>
        <FormSection title={t("Reset schedule")}>
          <ChoiceField
            label={t("Period")}
            options={[
              { value: "day", label: t("Daily") },
              { value: "month", label: t("Monthly") },
            ]}
            value={draft.period}
            onValueChange={(period) =>
              patch({ period: period as Budget["period"] })
            }
          />
          <FormField label={t("Time zone")}>
            <TimeZonePicker
              value={draft.timezone}
              onValueChange={(timezone) => patch({ timezone })}
            />
          </FormField>
          {draft.period === "month" && (
            <ChoiceField
              label={t("Reset day")}
              value={String(draft.resetDay)}
              options={Array.from({ length: 28 }, (_, i) => ({
                value: String(i + 1),
                label: String(i + 1),
              }))}
              onValueChange={(day) => patch({ resetDay: Number(day) })}
            />
          )}
          <ChoiceField
            label={t("Reset hour")}
            value={String(draft.resetHour)}
            options={Array.from({ length: 24 }, (_, i) => ({
              value: String(i),
              label: `${String(i).padStart(2, "0")}:00`,
            }))}
            onValueChange={(hour) => patch({ resetHour: Number(hour) })}
          />
        </FormSection>
        <FormSection title={t("Enforcement and alerts")}>
          <ChoiceField
            label={t("Mode")}
            options={[
              { value: "notify", label: t("Notify only") },
              { value: "block", label: t("Block and notify") },
            ]}
            value={draft.mode}
            onValueChange={(mode) => patch({ mode: mode as Budget["mode"] })}
          />
          <FormField
            label={t("Early warning (%)")}
            description={t("Leave blank to turn off early warnings.")}
            error={
              submitted && !warningOk
                ? t("Enter a percentage from 1 to 99.")
                : undefined
            }
          >
            <Input
              inputMode="numeric"
              placeholder="80"
              value={draft.warning}
              onChange={(e) => patch({ warning: e.target.value })}
            />
          </FormField>
          <SettingsRow
            label={t("Enabled")}
            description={t(
              "Alerts and blocking apply only while this budget is enabled.",
            )}
            stackOnNarrow={false}
          >
            <Switch
              aria-label={t("Enabled")}
              checked={draft.enabled}
              onCheckedChange={(enabled) => patch({ enabled })}
            />
          </SettingsRow>
        </FormSection>
        <ErrorNotice
          error={targetOptions.error ?? pinned.error ?? reloadError}
        />
        {conflict || uncertain ? (
          <ConflictNotice
            title={
              conflict ? t("Budget changed") : t("Save could not be confirmed")
            }
            description={
              budget
                ? t(
                    "Reload the saved budget before retrying. Your draft stays in this dialog.",
                  )
                : t("Check the budget list before creating it again.")
            }
            recover={{
              label: budget ? t("Reload budget") : t("Return to budgets"),
              onClick: () => {
                if (budget) void reload();
                else {
                  void cache.invalidateQueries({
                    queryKey: budgetKey(workspace.id),
                  });
                  onClose();
                }
              },
              pending: reloading,
            }}
          />
        ) : (
          <ErrorNotice error={mutation.error} />
        )}
      </form>
    </ModalFrame>
  );
}
