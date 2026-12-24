import { accountPath, groupPath } from "../configuration/settings-tabs";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useEffect, useRef } from "react";
import { useNavigate } from "react-router";
import { useTranslation } from "../i18n";
import { usePageVisible } from "../page-lifecycle";
import { accountStatus } from "../setup/account-status";
import { windowLabel } from "../setup/subscription-usage";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import {
  SettingsRow as ComposerSettingsRow,
  useComposerSettings,
} from "./composer-settings";
import panelStyles from "./composer-settings.module.css";
import {
  clampQuotaPercent,
  LOW_QUOTA_PERCENT,
  QuotaDetailPanel,
  QuotaFreshness,
  QuotaMeter,
  QuotaSummaryRow,
  type QuotaRingItem,
} from "./quota-primitives";
import styles from "./quota-primitives.module.css";

type Catalog = Schema<"SubscriptionCatalog">;
type AccountView = Schema<"SubscriptionAccountView">;
type CodexUsage = Schema<"CodexUsage">;
type MainAccount = Schema<"MainAccountSelection">;

export type CodexWindow = {
  id: string;
  label: string;
  remainingPercent: number;
  resetAtMs: number | null;
};

function isCodexUsage(
  usage: Schema<"UsageSnapshot">["usage"],
): usage is CodexUsage {
  return !!usage && "account_id" in usage;
}

export function codexProviderModelName(route?: string | null): string {
  if (!route) return "";
  const separator = route.indexOf(":");
  return separator >= 0 ? route.slice(separator + 1) : route;
}

export function codexLimitsForModel(
  usage: CodexUsage | null | undefined,
  modelRoute?: string | null,
): Schema<"UsageLimits"> | null | undefined {
  if (!usage) return undefined;
  const providerModel = codexProviderModelName(modelRoute);
  if (providerModel) {
    const specific = (usage.additional_rate_limits ?? []).find(
      (item) => item.metered_feature === providerModel,
    );
    if (specific) return specific.rate_limit;
  }
  return usage.rate_limit;
}

export function codexWindows(
  limits: Schema<"UsageLimits"> | null | undefined,
): CodexWindow[] {
  const raw = [limits?.primary_window, limits?.secondary_window].filter(
    (item): item is Schema<"UsageWindow"> => item != null,
  );
  return raw.map((item, index) => ({
    id: `${item.limit_window_seconds}:${index}`,
    label: windowLabel(item.limit_window_seconds),
    remainingPercent: clampQuotaPercent(100 - item.used_percent),
    resetAtMs: item.reset_at > 0 ? item.reset_at * 1000 : null,
  }));
}

export function useCodexSubscriptions(enabled: boolean, active = false) {
  const { client } = useTransport();
  const visible = usePageVisible();
  const query = useQuery<Catalog>({
    queryKey: ["subscriptions"],
    enabled,
    queryFn: ({ signal }) =>
      result(client.GET("/api/subscriptions", { signal })),
    // Share cache with Settings -> Subscriptions without its aggressive polling loop.
    staleTime: 60_000,
    refetchInterval: false,
    refetchOnWindowFocus: false,
    retry: false,
  });

  const wasActive = useRef(active);
  const { refetch } = query;
  useEffect(() => {
    const settled = wasActive.current && !active;
    wasActive.current = active;
    if (settled && visible && enabled) {
      void refetch({ cancelRefetch: false });
    }
  }, [active, enabled, refetch, visible]);

  return query;
}

function useRefreshCodexAccount(accountId: string | undefined) {
  const { client } = useTransport();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: () =>
      result(
        client.POST("/api/subscriptions/accounts/{account_id}/refresh", {
          params: { path: { account_id: accountId! } },
        }),
      ),
    onSuccess: (snapshot) => {
      if (accountId) {
        queries.setQueryData<Catalog>(["subscriptions"], (previous) =>
          previous
            ? {
                ...previous,
                accounts: previous.accounts.map((item) =>
                  item.account.id === accountId
                    ? { ...item, usage: snapshot }
                    : item,
                ),
              }
            : previous,
        );
      }
      void queries.invalidateQueries({ queryKey: ["subscriptions"] });
    },
  });
}

export type ResolvedCodexQuota =
  | {
      kind: "single";
      group: Schema<"SubscriptionGroupResource">;
      view: AccountView;
      status: ReturnType<typeof accountStatus>;
      usage?: CodexUsage;
      limits?: Schema<"UsageLimits"> | null;
      windows: CodexWindow[];
      low: boolean;
      exhausted: boolean;
    }
  | {
      kind: "group";
      group: Schema<"SubscriptionGroupResource">;
      verifiedAccountName?: string;
    }
  | {
      kind: "missing";
      group?: Schema<"SubscriptionGroupResource">;
    };

export function resolveCodexQuota(
  catalog: Catalog | undefined,
  groupId: string | undefined,
  modelId: string | undefined,
  modelRoute: string | undefined,
  mainAccount?: MainAccount | null,
): ResolvedCodexQuota | undefined {
  if (!catalog || !groupId) return undefined;
  const group = catalog.groups.find((item) => item.id === groupId);
  const members = group?.accounts ?? [];
  if (!group || !members.length) {
    return { kind: "missing", group };
  }
  if (members.length === 1) {
    const accountId = members[0].account;
    const view = catalog.accounts.find((item) => item.account.id === accountId);
    if (!view) return { kind: "missing", group };
    const status = accountStatus(
      view.authentication,
      view.account.enabled,
      view.usage,
    );
    const usage = isCodexUsage(view.usage.usage) ? view.usage.usage : undefined;
    const limits = codexLimitsForModel(usage, modelRoute);
    const windows = codexWindows(limits);
    const exhausted = !!limits && (!limits.allowed || limits.limit_reached);
    const low =
      windows.some((item) => item.remainingPercent <= LOW_QUOTA_PERCENT) ||
      exhausted;
    return {
      kind: "single",
      group,
      view,
      status,
      usage,
      limits,
      windows,
      low,
      exhausted,
    };
  }
  const verifiedAccountName =
    mainAccount &&
    mainAccount.group_id === group.id &&
    mainAccount.model_id === modelId &&
    members.some((member) => member.account === mainAccount.account_id)
      ? mainAccount.account_name
      : undefined;
  return { kind: "group", group, verifiedAccountName };
}

export function useCodexQuotaAlert({
  enabled,
  groupId,
  modelId,
  modelRoute,
  active = false,
}: {
  enabled: boolean;
  groupId?: string;
  modelId?: string;
  modelRoute?: string;
  active?: boolean;
}): string | undefined {
  const { t } = useTranslation();
  const query = useCodexSubscriptions(enabled, active);
  if (!enabled) return undefined;
  const resolved = resolveCodexQuota(query.data, groupId, modelId, modelRoute);
  if (resolved?.kind !== "single") return undefined;
  // Alert only for a single connected account with fresh, non-stale low usage evidence.
  if (
    !resolved.view.account.enabled ||
    resolved.status.kind !== "connected" ||
    resolved.status.stale
  )
    return undefined;
  const lowWindows = resolved.windows
    .filter((item) => item.remainingPercent <= LOW_QUOTA_PERCENT)
    .sort((a, b) => a.remainingPercent - b.remainingPercent);
  const lowest = lowWindows[0];
  if (!lowest) {
    if (resolved.exhausted) return t("Codex included allowance unavailable");
    return undefined;
  }
  return t("Codex quota low: {{window}} {{percent}}% left", {
    window: lowest.label,
    percent: Math.round(lowest.remainingPercent),
  });
}

function statusDetailMessage(
  status: ReturnType<typeof accountStatus>,
  t: ReturnType<typeof useTranslation>["t"],
): string {
  switch (status.kind) {
    case "paused":
      return t("Paused");
    case "reauthenticate":
      return t("Reauthentication required");
    case "login":
      return t("Sign-in required");
    case "unsupported":
      return t("Storage unsupported");
    default:
      return t("Usage windows unavailable");
  }
}

export function CodexQuotaPanel({
  groupId,
  modelId,
  modelRoute,
  mainAccount,
  active = false,
}: {
  groupId: string;
  modelId?: string;
  modelRoute?: string;
  mainAccount?: MainAccount | null;
  active?: boolean;
}) {
  const { t } = useTranslation();
  const settings = useComposerSettings();
  const navigate = useNavigate();
  const query = useCodexSubscriptions(true, active);
  const resolved = resolveCodexQuota(
    query.data,
    groupId,
    modelId,
    modelRoute,
    mainAccount,
  );
  const singleAccountId =
    resolved?.kind === "single" ? resolved.view.account.id : undefined;
  const refresh = useRefreshCodexAccount(singleAccountId);

  const openSubscriptions = () => {
    settings?.close();
    void navigate(
      singleAccountId ? accountPath(singleAccountId) : groupPath(groupId),
    );
  };

  const onQuotaPage = settings?.page === "quota";
  useEffect(() => {
    if (settings && onQuotaPage && resolved && resolved.kind !== "single") {
      settings.navigate("root");
    }
  }, [onQuotaPage, resolved, settings]);

  if (settings && onQuotaPage) {
    if (!resolved || resolved.kind !== "single") {
      return (
        <QuotaDetailPanel
          title={t("Codex quota")}
          helpLabel={t("About Codex quota")}
          helpText={t(
            "Cached allowance for this Codex subscription account. Refresh updates the account from Codex.",
          )}
          refreshLabel={t("Refresh quota")}
          refreshing={query.isFetching}
          onRefresh={() => void query.refetch()}
        >
          <p className={styles.message}>
            {query.isPending
              ? t("Checking allowance…")
              : t("Allowance unavailable")}
          </p>
        </QuotaDetailPanel>
      );
    }
    const { view, status, usage, windows, exhausted } = resolved;
    const snapshot = refresh.data ?? view.usage;
    const observedAt = snapshot.observed_at ?? 0;
    const observedAtMs = observedAt > 0 ? observedAt * 1000 : null;
    const refreshError = refresh.isError || !!snapshot.error;
    const stale = status.stale || refreshError;
    return (
      <QuotaDetailPanel
        title={t("Codex quota")}
        helpLabel={t("About Codex quota")}
        helpText={t(
          "Cached allowance for this Codex subscription account. Refresh updates the account from Codex.",
        )}
        refreshLabel={t("Refresh quota")}
        refreshing={refresh.isPending}
        onRefresh={status.canRefresh ? () => refresh.mutate() : undefined}
      >
        <section className={styles.group}>
          <div className={styles.groupHeader}>
            <span className={styles.groupName}>{view.account.name}</span>
            {usage?.plan_type && (
              <span className={styles.activeBadge}>{usage.plan_type}</span>
            )}
          </div>
          {windows.length > 0 ? (
            <div
              className={styles.windows}
              data-single={windows.length === 1 || undefined}
            >
              {windows.map((item) => (
                <QuotaMeter
                  key={item.id}
                  label={item.label}
                  remainingPercent={item.remainingPercent}
                  resetAtMs={item.resetAtMs}
                />
              ))}
            </div>
          ) : (
            <p className={styles.message}>
              {status.kind === "connected" || status.kind === "refresh"
                ? t("Usage windows unavailable")
                : statusDetailMessage(status, t)}
            </p>
          )}
          {exhausted && (
            <p className={styles.message}>
              {usage?.credits?.has_credits && resolved.group.allow_credits
                ? t(
                    "Included allowance reached; paid credits may still be used.",
                  )
                : t("Included allowance unavailable")}
            </p>
          )}
        </section>
        <QuotaFreshness
          observedAtMs={observedAtMs}
          stale={stale}
          warningMessage={
            snapshot.error
              ? t("Refresh failed; showing last known quota.")
              : undefined
          }
        />
        <Button
          variant="ghost"
          className={styles.footerLink}
          onClick={openSubscriptions}
        >
          <span>{t("Manage in Subscriptions")}</span>
          <ArrowRight aria-hidden />
        </Button>
      </QuotaDetailPanel>
    );
  }

  if (settings && settings.page !== "root") return null;

  if (!resolved) {
    return (
      <div className={panelStyles.modelControls}>
        <ComposerSettingsRow
          label={t("Quota")}
          value={query.isPending ? t("Checking…") : t("Manage subscriptions")}
          onClick={openSubscriptions}
        />
      </div>
    );
  }

  if (resolved.kind === "group") {
    const displayValue = resolved.verifiedAccountName ?? resolved.group.name;
    return (
      <div className={panelStyles.modelControls}>
        <ComposerSettingsRow
          label={t("Quota")}
          value={displayValue}
          onClick={openSubscriptions}
        />
      </div>
    );
  }

  if (resolved.kind === "missing") {
    return (
      <div className={panelStyles.modelControls}>
        <ComposerSettingsRow
          label={t("Quota")}
          value={t("Manage subscriptions")}
          onClick={openSubscriptions}
        />
      </div>
    );
  }

  const { view, status, windows, low } = resolved;
  if (!windows.length) {
    return (
      <div className={panelStyles.modelControls}>
        <ComposerSettingsRow
          label={t("Quota")}
          value={
            status.kind === "paused"
              ? t("Paused")
              : status.kind === "reauthenticate" || status.kind === "login"
                ? t("Sign in required")
                : status.kind === "unsupported"
                  ? t("Storage unsupported")
                  : t("Unavailable")
          }
          onClick={() => settings?.navigate("quota")}
        />
      </div>
    );
  }

  const rings: QuotaRingItem[] = windows.map((item) => ({
    id: item.id,
    label: item.label,
    remainingPercent: item.remainingPercent,
  }));
  const windowsText = windows
    .map((item) =>
      t("{{label}} {{percent}}% left", {
        label: item.label,
        percent: Math.round(item.remainingPercent),
      }),
    )
    .join(" · ");
  const ariaLabel = `${t("Quota")} · ${view.account.name} · ${windowsText}`;

  return (
    <QuotaSummaryRow
      groupLabel={view.account.name}
      rings={rings}
      ariaLabel={ariaLabel}
      title={ariaLabel}
      low={low}
      stale={status.stale}
      onClick={() => settings?.navigate("quota")}
    />
  );
}
