import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useEffect, useMemo, useRef } from "react";
import { useTranslation } from "../i18n";
import { usePageVisible } from "../page-lifecycle";
import { compactObservedTime, quotaTime } from "../setup/subscription-usage";
import { SettingsRow, SettingsSection } from "../shell/settings";
import {
  SettingsRow as ComposerSettingsRow,
  useComposerSettings,
} from "../conversations/composer-settings";
import panelStyles from "../conversations/composer-settings.module.css";
import {
  clampQuotaPercent,
  LOW_QUOTA_PERCENT,
  QuotaDetailPanel,
  QuotaFreshness,
  QuotaMeter,
  QuotaSummaryRow,
  type QuotaRingItem,
} from "../conversations/quota-primitives";
import quotaStyles from "../conversations/quota-primitives.module.css";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import styles from "./acp-usage.module.css";

type Usage = Schema<"AcpAgentUsage">;
type Group = Schema<"AcpUsageGroup">;
type Bucket = Schema<"AcpUsageBucket">;

export const acpUsageKey = (agentId: string) =>
  ["acp-agent-usage", agentId] as const;

export function activeAcpUsageGroup(
  groups: readonly Group[],
  modelId?: string | null,
): Group | undefined {
  if (!groups.length) return undefined;
  if (groups.length === 1) return groups[0];
  const id = (modelId ?? "").trim().toLowerCase();
  if (!id) return undefined;
  const isThirdParty =
    id.includes("claude") || id.includes("gpt") || id.includes("openai");
  const isGemini = id.includes("gemini");
  if (!isThirdParty && !isGemini) return undefined;
  return groups.find((group) => {
    const name = group.name.toLowerCase();
    return isThirdParty
      ? name.includes("claude") || name.includes("gpt")
      : name.includes("gemini");
  });
}

export function findQuotaBucket(
  group: Group | undefined,
  window: "5h" | "weekly",
): Bucket | undefined {
  const buckets = group?.buckets ?? [];
  return (
    buckets.find((item) => item.window.toLowerCase() === window) ??
    buckets.find((item) => {
      const id = item.id.toLowerCase();
      return window === "5h" ? id.includes("5h") : id.includes("week");
    })
  );
}

function windowHeading(
  bucket: Bucket,
  t: ReturnType<typeof useTranslation>["t"],
): string {
  const window = bucket.window.toLowerCase();
  if (window === "5h") return t("{{count}}h", { count: 5 });
  if (window === "weekly") return t("Weekly");
  return bucket.label;
}

function statusMessage(
  usage: Usage,
  t: ReturnType<typeof useTranslation>["t"],
): string {
  switch (usage.status) {
    case "api_key":
      return t("Quota is unavailable when signed in with a Gemini API key.");
    case "auth_required":
      return t("Sign in to the Antigravity CLI on this Host to view quota.");
    case "unsupported":
      return t(
        "Upgrade the Antigravity CLI to v1.5.22 or newer to view quota.",
      );
    case "executable_missing":
      return t("Install the Antigravity CLI on this Host to view quota.");
    case "unavailable":
    default:
      return t("Antigravity quota is temporarily unavailable.");
  }
}

export function useAcpUsage(
  agentId: string | undefined,
  { enabled = true }: { enabled?: boolean } = {},
) {
  const { client } = useTransport();
  return useQuery({
    queryKey: agentId ? acpUsageKey(agentId) : ["acp-agent-usage", "none"],
    enabled: !!agentId && enabled,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/acp-agents/{agent_id}/usage", {
          params: { path: { agent_id: agentId! } },
          signal,
        }),
      ),
    staleTime: 180_000,
    refetchInterval: false,
    refetchOnWindowFocus: false,
    retry: false,
  });
}

function useRefreshAcpUsage(agentId: string) {
  const { client } = useTransport();
  const queries = useQueryClient();
  return useMutation({
    mutationFn: () =>
      result(
        client.POST("/api/acp-agents/{agent_id}/usage/refresh", {
          params: { path: { agent_id: agentId } },
        }),
      ),
    onSuccess: (data) => {
      queries.setQueryData(acpUsageKey(agentId), data);
    },
  });
}

function AcpQuotaGroups({
  groups,
  activeGroupName,
  showActiveTag = false,
}: {
  groups: readonly Group[];
  activeGroupName?: string;
  showActiveTag?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className={quotaStyles.groups}>
      {groups.map((group) => {
        const fiveHour = findQuotaBucket(group, "5h");
        const weekly = findQuotaBucket(group, "weekly");
        const ordered = [fiveHour, weekly].filter(
          (item): item is Bucket => item != null,
        );
        const buckets = ordered.length ? ordered : (group.buckets ?? []);
        const isActive =
          showActiveTag &&
          groups.length > 1 &&
          activeGroupName != null &&
          group.name === activeGroupName;
        return (
          <section className={quotaStyles.group} key={group.name}>
            <div className={quotaStyles.groupHeader}>
              <span className={quotaStyles.groupName}>{group.name}</span>
              {isActive && (
                <span className={quotaStyles.activeBadge}>{t("Active")}</span>
              )}
            </div>
            <div
              className={quotaStyles.windows}
              data-single={buckets.length === 1 || undefined}
            >
              {buckets.map((bucket) => {
                const resetMs = bucket.reset_at
                  ? Date.parse(bucket.reset_at)
                  : NaN;
                return (
                  <QuotaMeter
                    key={`${group.name}:${bucket.id}`}
                    label={windowHeading(bucket, t)}
                    remainingPercent={bucket.remaining_percent}
                    resetAtMs={Number.isFinite(resetMs) ? resetMs : null}
                    fullWhen100
                  />
                );
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
}

function AcpQuotaEmptyState({
  usage,
  loading,
}: {
  usage?: Usage;
  loading: boolean;
}) {
  const { t } = useTranslation();
  if (!usage) {
    return (
      <p className={quotaStyles.message}>
        {loading
          ? t("Checking Antigravity quota…")
          : t("Antigravity quota is temporarily unavailable.")}
      </p>
    );
  }
  return (
    <div className={styles.messageBlock}>
      <p className={quotaStyles.message}>{statusMessage(usage, t)}</p>
      {usage.status === "api_key" && (
        <a
          className={styles.externalLink}
          href="https://aistudio.google.com/usage"
          target="_blank"
          rel="noreferrer"
        >
          {t("View usage in Google AI Studio ↗")}
        </a>
      )}
    </div>
  );
}

export function shortQuotaGroupName(name: string): string {
  const trimmed = name.trim();
  const lower = trimmed.toLowerCase();
  if (lower.includes("claude") && lower.includes("gpt")) return "Claude / GPT";
  if (/^gemini\b.*\bmodels?$/i.test(trimmed)) return "Gemini";
  return trimmed;
}

function orderedQuotaGroups(
  groups: readonly Group[] | undefined,
  activeGroup: Group | undefined,
): Group[] {
  const raw = groups ?? [];
  if (!raw.length) return [];
  return activeGroup
    ? [activeGroup, ...raw.filter((item) => item !== activeGroup)]
    : [...raw];
}

export function useAcpQuotaAlert(
  agentId: string | undefined,
  modelId?: string | null,
  active = false,
): string | undefined {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const usage = useAcpUsage(agentId, { enabled: !!agentId });

  // Trigger one throttled GET after an Antigravity turn settles while visible.
  // The backend 3-minute TTL absorbs frequent turn endings without extra CLI spawns.
  const wasActive = useRef(active);
  const { refetch } = usage;
  useEffect(() => {
    const settled = wasActive.current && !active;
    wasActive.current = active;
    if (settled && visible && agentId) {
      void refetch({ cancelRefetch: false });
    }
  }, [active, agentId, refetch, visible]);

  const data = usage.data;
  if (
    !agentId ||
    !data ||
    (data.status !== "ready" && data.status !== "unavailable")
  )
    return undefined;
  const activeGroup = activeAcpUsageGroup(data.groups ?? [], modelId);
  if (!activeGroup) return undefined;
  const fiveHour = findQuotaBucket(activeGroup, "5h");
  const weekly = findQuotaBucket(activeGroup, "weekly");
  const candidates = [
    fiveHour
      ? {
          remaining: clampQuotaPercent(fiveHour.remaining_percent),
          window: t("{{count}}h", { count: 5 }),
        }
      : undefined,
    weekly
      ? {
          remaining: clampQuotaPercent(weekly.remaining_percent),
          window: t("Weekly"),
        }
      : undefined,
  ]
    .filter((item): item is { remaining: number; window: string } => !!item)
    .filter((item) => item.remaining <= LOW_QUOTA_PERCENT)
    .sort((a, b) => a.remaining - b.remaining);
  const lowest = candidates[0];
  if (!lowest) return undefined;
  return t("Antigravity quota low: {{window}} {{percent}}% left", {
    window: lowest.window,
    percent: Math.round(lowest.remaining),
  });
}

export function AcpQuotaPanel({
  agentId,
  modelId,
}: {
  agentId: string;
  modelId?: string | null;
}) {
  const { t } = useTranslation();
  const settings = useComposerSettings();
  const usage = useAcpUsage(agentId);
  const refresh = useRefreshAcpUsage(agentId);

  const data = usage.data;
  const activeGroup = useMemo(
    () => activeAcpUsageGroup(data?.groups ?? [], modelId),
    [data?.groups, modelId],
  );
  const groups = useMemo(
    () => orderedQuotaGroups(data?.groups, activeGroup),
    [data?.groups, activeGroup],
  );

  const onQuotaPage = settings?.page === "quota";
  useEffect(() => {
    if (settings && onQuotaPage && data?.status === "api_key") {
      settings.navigate("root");
    }
  }, [data?.status, onQuotaPage, settings]);

  if (data?.status === "api_key") {
    return null;
  }

  const observedMs = data?.observed_at ? Date.parse(data.observed_at) : NaN;
  const stale =
    refresh.isError ||
    usage.isError ||
    (data?.status === "unavailable" && groups.length > 0);

  if (settings && onQuotaPage) {
    return (
      <QuotaDetailPanel
        title={t("Antigravity quota")}
        helpLabel={t("About Antigravity quota")}
        helpText={t(
          "5-hour and weekly quotas reported by your local Antigravity CLI. Cached for 3 minutes and refreshed on demand.",
        )}
        refreshLabel={t("Refresh quota")}
        refreshing={refresh.isPending}
        onRefresh={() => refresh.mutate()}
      >
        {groups.length > 0 ? (
          <AcpQuotaGroups
            groups={groups}
            activeGroupName={activeGroup?.name}
            showActiveTag
          />
        ) : (
          <AcpQuotaEmptyState
            usage={data}
            loading={usage.isPending || refresh.isPending}
          />
        )}
        <QuotaFreshness
          observedAtMs={Number.isFinite(observedMs) ? observedMs : null}
          stale={stale}
        />
      </QuotaDetailPanel>
    );
  }

  if (settings && settings.page !== "root") return null;

  const fiveHour = findQuotaBucket(activeGroup, "5h");
  const weekly = findQuotaBucket(activeGroup, "weekly");
  const hasGroupData =
    activeGroup != null &&
    (fiveHour != null || weekly != null) &&
    (data?.status === "ready" || data?.status === "unavailable");

  if (!hasGroupData) {
    const fallbackValue =
      groups.length > 0 &&
      (data?.status === "ready" || data?.status === "unavailable")
        ? t("View details")
        : usage.isPending
          ? t("Checking…")
          : data?.status === "auth_required"
            ? t("Sign in required")
            : t("Unavailable");
    return (
      <div className={panelStyles.modelControls}>
        <ComposerSettingsRow
          label={t("Quota")}
          value={fallbackValue}
          onClick={() => settings?.navigate("quota")}
        />
      </div>
    );
  }

  const rings: QuotaRingItem[] = [
    ...(fiveHour
      ? [
          {
            id: fiveHour.id,
            label: t("{{count}}h", { count: 5 }),
            remainingPercent: fiveHour.remaining_percent,
          },
        ]
      : []),
    ...(weekly
      ? [
          {
            id: weekly.id,
            label: t("Weekly"),
            remainingPercent: weekly.remaining_percent,
          },
        ]
      : []),
  ];
  const fivePercent =
    fiveHour != null
      ? Math.round(clampQuotaPercent(fiveHour.remaining_percent))
      : null;
  const weeklyPercent =
    weekly != null
      ? Math.round(clampQuotaPercent(weekly.remaining_percent))
      : null;
  const low = rings.some((item) => item.remainingPercent <= LOW_QUOTA_PERCENT);
  const groupShort = shortQuotaGroupName(activeGroup.name);
  const detailSummary =
    fivePercent != null && weeklyPercent != null
      ? t("Antigravity 5h quota: {{five}}% left · Weekly: {{weekly}}% left", {
          five: fivePercent,
          weekly: weeklyPercent,
        })
      : fivePercent != null
        ? t("Antigravity 5h quota: {{five}}% left", { five: fivePercent })
        : t("Antigravity weekly quota: {{weekly}}% left", {
            weekly: weeklyPercent!,
          });

  return (
    <QuotaSummaryRow
      groupLabel={groupShort}
      rings={rings}
      ariaLabel={`${groupShort} · ${detailSummary}`}
      title={`${activeGroup.name} · ${detailSummary}`}
      low={low}
      stale={data?.status === "unavailable" && groups.length > 0}
      onClick={() => settings?.navigate("quota")}
    />
  );
}

export function AcpQuotaSection({ agentId }: { agentId: string }) {
  const { t } = useTranslation();
  const usage = useAcpUsage(agentId);
  const refresh = useRefreshAcpUsage(agentId);
  const data = usage.data;
  const groups = data?.groups ?? [];
  const observedMs = data?.observed_at ? Date.parse(data.observed_at) : NaN;
  const hasObserved = Number.isFinite(observedMs) && observedMs > 0;
  const stale =
    refresh.isError ||
    usage.isError ||
    (data?.status === "unavailable" && groups.length > 0);

  const summary =
    usage.isPending && !data
      ? t("Checking Antigravity quota…")
      : groups.length > 0
        ? stale && hasObserved
          ? t("Refresh failed · Last observed {{time}}", {
              time: compactObservedTime(observedMs),
            })
          : hasObserved
            ? t("Updated {{time}}", { time: compactObservedTime(observedMs) })
            : t("Reported by local Antigravity CLI")
        : data
          ? statusMessage(data, t)
          : t("Antigravity quota is temporarily unavailable.");

  return (
    <SettingsSection title={t("Antigravity quota")}>
      <SettingsRow
        label={t("Account quota")}
        description={
          <span
            className={stale ? quotaStyles.warningText : undefined}
            title={hasObserved ? quotaTime(observedMs) : undefined}
          >
            {summary}
          </span>
        }
      >
        <Button
          variant="outline"
          size="sm"
          loading={refresh.isPending}
          onClick={() => refresh.mutate()}
        >
          {t("Refresh")}
        </Button>
      </SettingsRow>
      {groups.length > 0 ? (
        <div className={styles.sectionBody}>
          <AcpQuotaGroups groups={groups} />
        </div>
      ) : (
        data?.status === "api_key" && (
          <div className={styles.sectionBody}>
            <a
              className={styles.externalLink}
              href="https://aistudio.google.com/usage"
              target="_blank"
              rel="noreferrer"
            >
              {t("View usage in Google AI Studio ↗")}
            </a>
          </div>
        )
      )}
    </SettingsSection>
  );
}
