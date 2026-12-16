import {
  ArrowCounterClockwiseIcon,
  BuildingsIcon,
  GaugeIcon,
  PauseIcon,
  PencilSimpleIcon,
  PlayIcon,
  PlusIcon,
  RobotIcon,
  TrashIcon,
  UserCircleIcon,
  WebhooksLogoIcon,
} from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ChoiceField,
  MenuItem,
  MenuSeparator,
  ModalFrame,
} from "a13n-ui";
import { useRef, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { data, ifMatch, rowTag } from "../../shared/api";
import {
  CollectionFooter,
  Empty,
  Pagination,
  ResourceIdentity,
  ResourceTable,
  useCursor,
} from "../../shared/collection";
import { exactCost, formatCost } from "../../shared/cost";
import { ConflictNotice } from "../../shared/dialogs";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { RefreshButton } from "../../shared/time-range";
import { BudgetDialog, type BudgetSeed } from "./budget-dialog";
import {
  budgetKey,
  budgetQueries,
  type Budget,
  type BudgetFilters,
  type BudgetScope,
} from "./budget-queries";
import styles from "./budgets.module.css";

const stateLabels = {
  normal: "Normal",
  warning: "Warning",
  exceeded: "Exceeded",
  disabled: "Disabled",
} as const;
const corePeriods = ["day", "month"] as const;
const refreshMs = 30_000;

export function BudgetOverviewNotice({ onOpen }: { onOpen: () => void }) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace, can } = useWorkspace();
  const admin = can("admin");
  const { data: budgets } = useQuery({
    queryKey: [...budgetKey(workspace.id), admin, "overview"],
    queryFn: ({ signal }) => budgetQueries(client, workspace.id).all(signal),
    refetchInterval: refreshMs,
  });
  const alerts = (budgets ?? []).filter(
    (budget) => budget.state === "warning" || budget.state === "exceeded",
  );
  if (!alerts.length) return null;
  const blocking = alerts.filter((budget) => budget.blocking).length;
  return (
    <div
      className={styles.notice}
      data-state={blocking ? "exceeded" : "warning"}
      role="status"
    >
      <GaugeIcon size={19} aria-hidden="true" />
      <div>
        <strong>{t("Budget attention needed")}</strong>
        <span>
          {t("{{count}} budgets at or above their threshold", {
            count: alerts.length,
          })}
          {blocking > 0 && (
            <> · {t("{{count}} blocking execution", { count: blocking })}</>
          )}
        </span>
      </div>
      <Button size="sm" variant="outline" onClick={onOpen}>
        {t("Open budgets")}
      </Button>
    </div>
  );
}

function BudgetState({ budget }: { budget: Budget }) {
  const { t } = useTranslation();
  return (
    <StatePill state={budget.state} label={t(stateLabels[budget.state])} />
  );
}

function BudgetUsage({
  budget,
  prominent = false,
}: {
  budget: Budget;
  prominent?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const locale = i18n.resolvedLanguage;
  const percent = new Intl.NumberFormat(locale, {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(budget.progress_percent / 100);
  const format =
    budget.metric === "usd"
      ? formatCost
      : (value: string) => BigInt(value.split(".")[0]!).toLocaleString(locale);
  return (
    <div
      className={styles.usage}
      data-prominent={prominent || undefined}
      data-state={budget.state}
    >
      <div className={styles.figures}>
        <strong
          title={
            budget.metric === "usd" ? exactCost(budget.spent_amount) : undefined
          }
        >
          {format(budget.spent_amount)}
        </strong>
        <span
          title={
            budget.metric === "usd" ? exactCost(budget.limit_amount) : undefined
          }
        >
          / {format(budget.limit_amount)}
          {budget.metric === "tokens" && ` ${t("tokens")}`}
        </span>
      </div>
      <div className={styles.progressLine}>
        <div
          className={styles.track}
          role="progressbar"
          aria-label={t("Budget used")}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.min(100, Math.max(0, budget.progress_percent))}
          aria-valuetext={percent}
        >
          <div
            style={{
              width: `${Math.min(100, Math.max(0, budget.progress_percent))}%`,
            }}
          />
        </div>
        <span>{percent}</span>
      </div>
      {budget.unpriced_requests > 0 && (
        <small>
          {t("{{count}} unpriced requests", {
            count: budget.unpriced_requests,
          })}
        </small>
      )}
    </div>
  );
}

function BudgetTiming({
  budget,
  relative = false,
}: {
  budget: Budget;
  relative?: boolean;
}) {
  const { t } = useTranslation();
  const clock = `${String(budget.reset_hour).padStart(2, "0")}:00`;
  const manuallyReset =
    Boolean(budget.last_reset_at) &&
    budget.effective_start > budget.period_start;
  return (
    <div className={styles.cell}>
      <span>
        {budget.period === "month"
          ? t("Monthly · Day {{day}}, {{clock}} ({{zone}})", {
              day: budget.reset_day,
              clock,
              zone: budget.timezone,
            })
          : t("Daily · {{clock}} ({{zone}})", { clock, zone: budget.timezone })}
      </span>
      <small>
        {t("Next reset")}{" "}
        <Timestamp value={budget.period_end} relative={relative} />
      </small>
      {manuallyReset && budget.last_reset_at && (
        <small>
          {t("Last reset")} <Timestamp value={budget.last_reset_at} />
        </small>
      )}
    </div>
  );
}

type BudgetAction =
  | { kind: "edit"; budget?: Budget; seed?: BudgetSeed }
  | { kind: "reset" | "delete" | "toggle"; budget: Budget };

function BudgetConfirmation({
  kind,
  budget,
  onClose,
  finalFocus,
}: {
  kind: "reset" | "delete" | "toggle";
  budget: Budget;
  onClose: () => void;
  finalFocus: RefObject<HTMLButtonElement | null>;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace } = useWorkspace(),
    cache = useQueryClient();
  const http = client.workspace(workspace.id);
  const title =
    kind === "reset"
      ? t("Reset current period")
      : kind === "delete"
        ? t("Delete budget")
        : budget.enabled
          ? t("Disable budget")
          : t("Enable budget");
  const mutation = useMutation({
    mutationFn: async () => {
      const options = {
        params: { path: { budget_id: budget.id } },
        headers: ifMatch(rowTag(budget)),
      };
      if (kind === "reset")
        data(await http.POST("/api/v1/budgets/{budget_id}/reset", options));
      else if (kind === "delete")
        await http.DELETE("/api/v1/budgets/{budget_id}", options);
      else
        data(
          await http.PATCH("/api/v1/budgets/{budget_id}", {
            ...options,
            body: { enabled: !budget.enabled },
          }),
        );
    },
    onSuccess: () => {
      void cache.invalidateQueries({ queryKey: budgetKey(workspace.id) });
      onClose();
    },
  });
  const conflict =
    mutation.error instanceof ApiError &&
    [404, 412].includes(mutation.error.status);
  const uncertain =
    mutation.isError &&
    (!(mutation.error instanceof ApiError) || mutation.error.status >= 500);
  const description =
    kind === "reset"
      ? t(
          "This sets current usage to zero and re-arms alerts. Usage history and the next scheduled reset stay the same.",
        )
      : kind === "delete"
        ? t(
            "This removes the budget and its alerts. Usage history is preserved.",
          )
        : budget.enabled
          ? t(
              "This stops budget alerts and blocking. Usage continues to be counted.",
            )
          : t("Alerts and blocking resume using the current period’s usage.");
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      finalFocus={finalFocus}
      title={title}
      description={description}
      closeLabel={t("Close")}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            {t("Cancel")}
          </Button>
          <Button
            variant={kind === "delete" ? "destructive" : "default"}
            loading={mutation.isPending}
            disabled={conflict || uncertain}
            onClick={() => mutation.mutate()}
          >
            {title}
          </Button>
        </>
      }
    >
      <p className={styles.subject}>
        {budget.target_name} ·{" "}
        {budget.period === "day" ? t("Daily") : t("Monthly")} ·{" "}
        {budget.metric === "usd" ? t("USD ($)") : t("Tokens")}
      </p>
      {conflict || uncertain ? (
        <ConflictNotice
          title={
            conflict ? t("Budget changed") : t("Save could not be confirmed")
          }
          description={t("Check the latest budget state before trying again.")}
          recover={{
            label: t("Return to budgets"),
            onClick: () => {
              void cache.invalidateQueries({
                queryKey: budgetKey(workspace.id),
              });
              onClose();
            },
          }}
        />
      ) : (
        <ErrorNotice error={mutation.error} />
      )}
    </ModalFrame>
  );
}

export function Budgets({
  filters,
  onFilters,
}: {
  filters: BudgetFilters;
  onFilters: (filters: BudgetFilters) => void;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace, can, basePath } = useWorkspace();
  const admin = can("admin"),
    writable = admin && !workspace.archived_at;
  const page = useCursor([admin, filters]),
    cache = useQueryClient();
  const queries = budgetQueries(client, workspace.id),
    key = budgetKey(workspace.id);
  const core = useQuery({
    queryKey: [...key, admin, "workspace"],
    queryFn: ({ signal }) => queries.workspace(signal),
    refetchInterval: refreshMs,
  });
  const list = useQuery({
    queryKey: [...key, admin, "list", filters, page.cursor],
    queryFn: ({ signal }) => queries.list(filters, page.cursor, signal),
    refetchInterval: refreshMs,
  });
  const [action, setAction] = useState<BudgetAction>();
  const newButton = useRef<HTMLButtonElement>(null);
  const items = list.data?.items ?? [];
  const pinned = filters.agent_id ?? filters.principal_id;
  return (
    <div className={styles.budgets}>
      <section
        className={styles.section}
        aria-labelledby="workspace-budget-title"
      >
        <div className={styles.heading}>
          <div>
            <h2 id="workspace-budget-title">{t("Workspace budgets")}</h2>
            <p>
              {t(
                "Shared limits for all agents and service accounts in this workspace.",
              )}
            </p>
          </div>
          {admin && (
            <Button
              size="sm"
              variant="outline"
              render={<Link to={`${basePath}/settings/webhooks`} />}
            >
              <WebhooksLogoIcon size={14} aria-hidden="true" />
              {t("Configure budget webhooks")}
            </Button>
          )}
        </div>
        {core.isPending ? (
          <Loading variant="cards" />
        ) : core.error ? (
          <ErrorNotice error={core.error} retry={() => void core.refetch()} />
        ) : (
          <div className={styles.cards}>
            {corePeriods.map((period) => {
              const budgets = (core.data?.items ?? []).filter(
                (budget) => budget.period === period,
              );
              return (
                <article className={styles.card} key={period}>
                  <h3>
                    {period === "day"
                      ? t("Daily workspace budgets")
                      : t("Monthly workspace budgets")}
                  </h3>
                  {budgets.length ? (
                    budgets.map((budget) => (
                      <div className={styles.coreBudget} key={budget.id}>
                        <div className={styles.cardLabel}>
                          <span>
                            {budget.metric === "usd"
                              ? t("USD ($)")
                              : t("Tokens")}
                          </span>
                          <BudgetState budget={budget} />
                        </div>
                        <BudgetUsage budget={budget} prominent />
                        <BudgetTiming budget={budget} />
                        {writable && (
                          <div className={styles.cardActions}>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() =>
                                setAction({ kind: "edit", budget })
                              }
                            >
                              {t("Edit")}
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() =>
                                setAction({ kind: "reset", budget })
                              }
                            >
                              {t("Reset period")}
                            </Button>
                          </div>
                        )}
                      </div>
                    ))
                  ) : (
                    <p className={styles.emptyCore}>
                      {t("No limit set for this period.")}
                    </p>
                  )}
                  {writable && budgets.length < 2 && (
                    <Button
                      size="sm"
                      variant={budgets.length ? "ghost" : "outline"}
                      onClick={() =>
                        setAction({
                          kind: "edit",
                          seed: {
                            scope: "workspace",
                            period,
                            metric:
                              budgets[0]?.metric === "usd" ? "tokens" : "usd",
                          },
                        })
                      }
                    >
                      <PlusIcon size={14} aria-hidden="true" />
                      {budgets.length === 0
                        ? t("Set workspace budget")
                        : budgets[0]?.metric === "usd"
                          ? t("Add token limit")
                          : t("Add USD limit")}
                    </Button>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
      <section className={styles.section} aria-labelledby="all-budget-title">
        <div className={styles.heading}>
          <h2 id="all-budget-title">{t("All budgets")}</h2>
          <div className={styles.toolbar}>
            <ChoiceField
              label={t("Scope")}
              variant="filter"
              value={filters.scope ?? "all"}
              options={[
                { value: "all", label: t("All scopes") },
                { value: "workspace", label: t("Workspace") },
                { value: "agent", label: t("Agents") },
                ...(admin
                  ? [{ value: "service_account", label: t("Service accounts") }]
                  : []),
              ]}
              onValueChange={(scope) =>
                onFilters(
                  scope === "all" ? {} : { scope: scope as BudgetScope },
                )
              }
            />
            <RefreshButton
              pending={core.isFetching || list.isFetching}
              onRefresh={() => void cache.invalidateQueries({ queryKey: key })}
            />
            {writable && (
              <Button
                ref={newButton}
                size="sm"
                onClick={() => setAction({ kind: "edit", seed: filters })}
              >
                <PlusIcon size={14} />
                {t("New budget")}
              </Button>
            )}
          </div>
        </div>
        {pinned && (
          <div className={styles.targetFilter}>
            <span>
              {t("Target")} <strong>{items[0]?.target_name ?? pinned}</strong>
            </span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => onFilters({ scope: filters.scope })}
            >
              {t("Clear target filter")}
            </Button>
          </div>
        )}
        {list.isPending ? (
          <Loading variant="table" columns={5} rows={4} />
        ) : list.error ? (
          <ErrorNotice error={list.error} retry={() => void list.refetch()} />
        ) : (
          <>
            {items.length ? (
              <ResourceTable
                items={items}
                caption={t("All budgets")}
                rowMenuLabel={t("Budget actions")}
                rowMenuVisibility="always"
                rowMenu={
                  writable
                    ? (budget) => (
                        <>
                          <MenuItem
                            onClick={() => setAction({ kind: "edit", budget })}
                          >
                            <PencilSimpleIcon size={14} aria-hidden="true" />
                            {t("Edit")}
                          </MenuItem>
                          <MenuItem
                            onClick={() => setAction({ kind: "reset", budget })}
                          >
                            <ArrowCounterClockwiseIcon
                              size={14}
                              aria-hidden="true"
                            />
                            {t("Reset current period")}
                          </MenuItem>
                          <MenuItem
                            onClick={() =>
                              setAction({ kind: "toggle", budget })
                            }
                          >
                            {budget.enabled ? (
                              <PauseIcon size={14} aria-hidden="true" />
                            ) : (
                              <PlayIcon size={14} aria-hidden="true" />
                            )}
                            {budget.enabled ? t("Disable") : t("Enable")}
                          </MenuItem>
                          <MenuSeparator />
                          <MenuItem
                            variant="destructive"
                            onClick={() =>
                              setAction({ kind: "delete", budget })
                            }
                          >
                            <TrashIcon size={14} aria-hidden="true" />
                            {t("Delete")}
                          </MenuItem>
                        </>
                      )
                    : undefined
                }
                columns={[
                  {
                    label: t("Target"),
                    tone: "primary",
                    render: (budget) => (
                      <div className={styles.cell}>
                        <ResourceIdentity
                          name={budget.target_name}
                          resourceId={
                            budget.agent_id ??
                            budget.principal_id ??
                            workspace.id
                          }
                          icon={
                            budget.scope === "workspace" ? (
                              <BuildingsIcon size={16} />
                            ) : budget.scope === "agent" ? (
                              <RobotIcon size={16} />
                            ) : (
                              <UserCircleIcon size={16} />
                            )
                          }
                          to={
                            budget.agent_id
                              ? `${basePath}/agents/${budget.agent_id}`
                              : budget.principal_id
                                ? `${basePath}/settings/service-accounts/${budget.principal_id}`
                                : `${basePath}/settings`
                          }
                        />
                        {!budget.target_active && (
                          <StatePill
                            state="disabled"
                            label={
                              budget.scope === "agent"
                                ? t("Archived")
                                : t("Disabled")
                            }
                          />
                        )}
                      </div>
                    ),
                  },
                  {
                    label: t("Period and reset schedule"),
                    render: (budget) => (
                      <BudgetTiming budget={budget} relative />
                    ),
                  },
                  {
                    label: t("Mode"),
                    render: (budget) => (
                      <div className={styles.cell}>
                        <span>
                          {budget.mode === "block"
                            ? t("Block at 100%")
                            : t("Notify only")}
                        </span>
                        {budget.warning_percent !== null && (
                          <small>
                            {t("Warn at {{percent}}%", {
                              percent: budget.warning_percent,
                            })}
                          </small>
                        )}
                      </div>
                    ),
                  },
                  {
                    label: t("Usage"),
                    align: "right",
                    render: (budget) => <BudgetUsage budget={budget} />,
                  },
                  {
                    label: t("State"),
                    render: (budget) => <BudgetState budget={budget} />,
                  },
                ]}
              />
            ) : (
              <Empty
                icon={<GaugeIcon aria-hidden="true" />}
                title={t("No budgets found")}
                description={t(
                  "Budgets track current usage against recurring limits.",
                )}
              />
            )}
            {(items.length > 0 || page.previous) && (
              <CollectionFooter
                count={
                  page.previous || list.data?.next_cursor
                    ? t("{{count}} budgets on this page", {
                        count: items.length,
                      })
                    : t("{{count}} budgets", { count: items.length })
                }
              >
                <Pagination page={page} next={list.data?.next_cursor} />
              </CollectionFooter>
            )}
          </>
        )}
      </section>
      {writable &&
        action &&
        (action.kind === "edit" ? (
          <BudgetDialog
            budget={action.budget}
            seed={action.seed}
            finalFocus={newButton}
            onClose={() => setAction(undefined)}
          />
        ) : (
          <BudgetConfirmation
            kind={action.kind}
            budget={action.budget}
            finalFocus={newButton}
            onClose={() => setAction(undefined)}
          />
        ))}
    </div>
  );
}
