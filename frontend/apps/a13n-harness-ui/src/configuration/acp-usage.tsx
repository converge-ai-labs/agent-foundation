import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowClockwise } from "@phosphor-icons/react";
import {
  Button,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "a13n-ui";
import { useEffect, useMemo, useRef } from "react";
import { useTranslation } from "../i18n";
import { usePageVisible } from "../page-lifecycle";
import { compactObservedTime, quotaTime } from "../setup/subscription-usage";
import { HelpTip } from "../shell/help-tip";
import { SettingsRow, SettingsSection } from "../shell/settings";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import styles from "./acp-usage.module.css";

type Usage = Schema<"AcpAgentUsage">;
type Group = Schema<"AcpUsageGroup">;
type Bucket = Schema<"AcpUsageBucket">;

const LOW_QUOTA_PERCENT = 20;

export const acpUsageKey = (agentId: string) =>
  ["acp-agent-usage", agentId] as const;

export function activeAcpUsageGroup(
  groups: readonly Group[],
  modelId?: string | null,
): Group | undefined {
  if (!groups.length) return undefined;
  const id = (modelId ?? "").toLowerCase();
  const isThirdParty =
    id.includes("claude") || id.includes("gpt") || id.includes("openai");
  const match = groups.find((group) => {
    const name = group.name.toLowerCase();
    return isThirdParty
      ? name.includes("claude") || name.includes("gpt")
      : name.includes("gemini");
  });
  return match ?? groups[0];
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

function QuotaMeter({ bucket }: { bucket: Bucket }) {
  const { t } = useTranslation();
  const remaining = Math.max(0, Math.min(100, bucket.remaining_percent));
  const percent = Math.round(remaining);
  const low = remaining <= LOW_QUOTA_PERCENT;
  const heading = windowHeading(bucket, t);
  const resetMs = bucket.reset_at ? Date.parse(bucket.reset_at) : NaN;
  const hasReset = Number.isFinite(resetMs) && resetMs > 0;
  return (
    <div className={styles.meter} data-low={low || undefined}>
      <div className={styles.meterHeading}>
        <span>{heading}</span>
        <span className={styles.percent}>
          {t("{{percent}}% left", { percent })}
        </span>
      </div>
      <meter
        min={0}
        max={100}
        value={remaining}
        aria-label={t("{{label}} remaining", { label: heading })}
      />
      <span
        className={styles.reset}
        title={hasReset ? quotaTime(resetMs) : undefined}
      >
        {hasReset
          ? t("Resets {{time}}", { time: quotaTime(resetMs, true) })
          : remaining >= 100
            ? t("Full allowance")
            : t("Reset time unavailable")}
      </span>
    </div>
  );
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
    <div className={styles.groups}>
      {groups.map((group) => {
        const fiveHour = findQuotaBucket(group, "5h");
        const weekly = findQuotaBucket(group, "weekly");
        const ordered = [fiveHour, weekly].filter(
          (item): item is Bucket => item != null,
        );
        const buckets = ordered.length ? ordered : (group.buckets ?? []);
        const isActive =
          showActiveTag && groups.length > 1 && group.name === activeGroupName;
        return (
          <section className={styles.group} key={group.name}>
            <div className={styles.groupHeader}>
              <span className={styles.groupName}>{group.name}</span>
              {isActive && (
                <span className={styles.activeBadge}>{t("Active")}</span>
              )}
            </div>
            <div className={styles.windows}>
              {buckets.map((bucket) => (
                <QuotaMeter
                  key={`${group.name}:${bucket.id}`}
                  bucket={bucket}
                />
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

function AcpQuotaFreshness({
  usage,
  refreshError,
}: {
  usage?: Usage;
  refreshError?: boolean;
}) {
  const { t } = useTranslation();
  const observedMs = usage?.observed_at ? Date.parse(usage.observed_at) : NaN;
  const hasObserved = Number.isFinite(observedMs) && observedMs > 0;
  const stale =
    refreshError ||
    (usage?.status === "unavailable" && (usage.groups?.length ?? 0) > 0);
  if (!hasObserved && !stale) return null;
  return (
    <div className={styles.freshness}>
      {stale && (
        <span className={styles.warningText}>
          {t("Refresh failed; showing last known quota.")}
        </span>
      )}
      {hasObserved && (
        <span title={quotaTime(observedMs)}>
          {stale
            ? t("Last observed {{time}}", {
                time: compactObservedTime(observedMs),
              })
            : t("Updated {{time}}", {
                time: compactObservedTime(observedMs),
              })}
        </span>
      )}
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
      <p className={styles.message}>
        {loading
          ? t("Checking Antigravity quota…")
          : t("Antigravity quota is temporarily unavailable.")}
      </p>
    );
  }
  return (
    <div className={styles.messageBlock}>
      <p className={styles.message}>{statusMessage(usage, t)}</p>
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

export function AcpQuotaRing({
  agentId,
  modelId,
  active = false,
}: {
  agentId: string;
  modelId?: string | null;
  active?: boolean;
}) {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const usage = useAcpUsage(agentId);
  const refresh = useRefreshAcpUsage(agentId);

  // Trigger one throttled GET after an Antigravity turn settles while visible.
  // The backend 3-minute TTL absorbs frequent turn endings without extra CLI spawns.
  const wasActive = useRef(active);
  const { refetch } = usage;
  useEffect(() => {
    const settled = wasActive.current && !active;
    wasActive.current = active;
    if (settled && visible) {
      void refetch({ cancelRefetch: false });
    }
  }, [active, refetch, visible]);

  const data = usage.data;
  const groups = useMemo(() => {
    const raw = data?.groups ?? [];
    if (!raw.length) return [];
    const current = activeAcpUsageGroup(raw, modelId);
    return current ? [current, ...raw.filter((item) => item !== current)] : raw;
  }, [data?.groups, modelId]);

  if (data?.status === "api_key") {
    return null;
  }

  const activeGroup = groups[0];
  const fiveHour = findQuotaBucket(activeGroup, "5h");
  const weekly = findQuotaBucket(activeGroup, "weekly");
  const hasRingData =
    fiveHour != null &&
    (data?.status === "ready" || data?.status === "unavailable");
  const remaining = hasRingData
    ? Math.max(0, Math.min(100, fiveHour.remaining_percent))
    : 0;
  const fivePercent = Math.round(remaining);
  const low = hasRingData && remaining <= LOW_QUOTA_PERCENT;
  const exhausted = hasRingData && remaining <= 0;
  const stale = data?.status === "unavailable" && groups.length > 0;

  const label = hasRingData
    ? weekly != null
      ? t("Antigravity 5h quota: {{five}}% left · Weekly: {{weekly}}% left", {
          five: fivePercent,
          weekly: Math.round(
            Math.max(0, Math.min(100, weekly.remaining_percent)),
          ),
        })
      : t("Antigravity 5h quota: {{five}}% left", { five: fivePercent })
    : usage.isPending
      ? t("Checking Antigravity quota…")
      : t("Antigravity quota unavailable");

  return (
    <Popover>
      <PopoverTrigger
        render={
          <button
            type="button"
            className={styles.trigger}
            data-low={low || undefined}
            data-exhausted={exhausted || undefined}
            data-unavailable={!hasRingData || undefined}
            data-stale={stale || undefined}
            aria-label={label}
            title={label}
          />
        }
      >
        <svg className={styles.ring} viewBox="0 0 18 18" aria-hidden="true">
          <circle className={styles.track} cx="9" cy="9" r="6.5" />
          {hasRingData && remaining > 0 && (
            <circle
              className={styles.progress}
              cx="9"
              cy="9"
              r="6.5"
              pathLength="100"
              strokeDasharray="100"
              strokeDashoffset={100 - remaining}
              transform="rotate(-90 9 9)"
            />
          )}
        </svg>
      </PopoverTrigger>
      <PopoverPopup
        side="top"
        align="end"
        initialFocus={false}
        className={styles.popup}
      >
        <div className={styles.popupHeader}>
          <PopoverTitle className={styles.popupTitle}>
            {t("Antigravity quota")}
          </PopoverTitle>
          <HelpTip label={t("About Antigravity quota")}>
            {t(
              "5-hour and weekly quotas reported by your local Antigravity CLI. Cached for 3 minutes and refreshed on demand.",
            )}
          </HelpTip>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={t("Refresh quota")}
            title={t("Refresh quota")}
            loading={refresh.isPending}
            onClick={() => refresh.mutate()}
          >
            <ArrowClockwise />
          </Button>
        </div>
        <div className={styles.popupBody}>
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
          <AcpQuotaFreshness
            usage={data}
            refreshError={refresh.isError || usage.isError}
          />
        </div>
      </PopoverPopup>
    </Popover>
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
            className={stale ? styles.warningText : undefined}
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
