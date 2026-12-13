import { usePageVisible } from "../page-lifecycle";
import { reasoningModeLabel } from "./reasoning-mode-picker";
import { speedLabel } from "./speed-label";
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useGuestAccess, useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import {
  Button,
  Popover,
  PopoverTrigger,
  PopoverPopup,
  PopoverTitle,
  ScrollArea,
} from "a13n-ui";
import { useOperation } from "./queries";
import { HelpTip } from "../shell/help-tip";
import { ErrorNotice } from "../shell/ui";
import { useTranslation } from "../i18n";
import { modelControlMessage } from "./model-control-messages";
import {
  elapsedTime,
  usageSummary,
  useContextUsage,
  useThreadUsage,
} from "./usage";
import { ContextDetails, UsageDetails } from "./usage-details";
import styles from "./composer-status.module.css";
import { useDebug } from "../shell/debug";
import {
  ArrowClockwise,
  CircleHalf,
  CurrencyDollar,
} from "@phosphor-icons/react";

export function ComposerStatus({
  threadId,
  receipt,
  busy = false,
  liveTokens,
  liveRecordId,
  acpContext,
  acpCost,
  acpUsageCoverage,
  external = false,
}: {
  threadId: string;
  receipt?: string | null;
  busy?: boolean;
  liveTokens?: number;
  liveRecordId?: string;
  acpContext?: { used: number; size: number } | null;
  acpCost?: Schema<"PeerSessionCost">;
  acpUsageCoverage?: Schema<"PeerUsageCoverage">;
  external?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { enabled: debug } = useDebug();
  const guest = useGuestAccess();
  const { client } = useTransport();
  const [detail, setDetail] = useState<string | null>(null);
  const activity = useQuery({
    queryKey: ["thread", threadId, "status"],
    enabled: !!threadId && !receipt && !guest && debug,
    queryFn: async ({ signal }) => {
      const rows = await result(
        client.POST("/api/threads/activity/lookup", {
          body: { thread_ids: [threadId] },
          signal,
        }),
      );
      return rows.find((row) => row.thread.thread_id === threadId) ?? null;
    },
  });
  const observed = useOperation(threadId, receipt);
  const row = activity.data;
  const operation = observed.data ?? row?.latest_operation;
  const mainAccount = operation
    ? operation.main_account
    : row?.thread.last_execution?.main_account;
  const active =
    busy ||
    operation?.status === "running" ||
    operation?.status === "preparing";
  const inspectionEnabled = !guest && (debug || detail !== null);
  const inspection = useQuery({
    enabled: inspectionEnabled,
    queryKey: ["thread", threadId, "configuration"],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/configuration", {
          params: { path: { thread_id: threadId } },
          signal,
        }),
      ),
  });
  const captured = inspection.data;
  const capturedAgent =
    active &&
    (captured?.capture_source !== "active_operation" ||
      captured.receipt_id !== operation?.receipt.receipt_id)
      ? undefined
      : captured?.captured?.agent;
  const usage = useThreadUsage(threadId);
  const context = useContextUsage(threadId);
  const contextBody = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState(Date.now);
  const visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active, operation?.receipt.receipt_id, visible]);
  const { refetch: refreshContext } = context;
  useEffect(() => {
    if (visible && detail === "Context")
      void refreshContext({ cancelRefetch: false });
  }, [active, detail, liveRecordId, refreshContext, visible]);
  const tokens =
    acpContext === null
      ? undefined
      : (acpContext?.used ??
        (external ? undefined : liveTokens) ??
        context.data?.latest_request_tokens);
  const contextData =
    acpContext === null
      ? context.data
        ? {
            ...context.data,
            latest_request_tokens: null,
            context_window: null,
          }
        : undefined
      : acpContext
        ? {
            ...context.data,
            thread_id: threadId,
            latest_request_tokens: acpContext.used,
            context_window: acpContext.size,
          }
        : context.data;
  const summary = usageSummary(
    usage.data,
    contextData ? { ...contextData, latest_request_tokens: tokens } : undefined,
  );
  const peerCost =
    !guest && external
      ? (acpCost ?? context.data?.peer_reported_session_cost)
      : undefined;
  const peerCoverage =
    !guest && external
      ? (acpUsageCoverage ?? context.data?.peer_usage_coverage)
      : undefined;
  const peerTier = !guest && external ? context.data?.peer_tier : undefined;
  const peerAmount = peerCost
    ? `${Intl.NumberFormat(i18n.resolvedLanguage, { maximumSignificantDigits: 8 }).format(peerCost.amount)} ${peerCost.currency}`
    : undefined;
  const peerCostDescription = peerAmount
    ? t("{{metric}}: {{value}}", {
        metric: t("Peer-reported session cost"),
        value: peerAmount,
      })
    : undefined;
  const hideExternalContext =
    external &&
    !debug &&
    tokens == null &&
    contextData?.context_window == null &&
    !peerCoverage?.context_breakdown &&
    !peerTier &&
    summary.cache == null;
  const percent = summary.contextPercent;
  const contextLabel = percent == null ? "—" : `${Math.round(percent)}%`;
  const stale = !!(
    usage.error ||
    (inspectionEnabled && inspection.error) ||
    context.error ||
    observed.error ||
    (debug && activity.error)
  );
  return (
    <div className={styles.bar}>
      <div className={styles.metrics} data-debug={debug || undefined}>
        {debug && mainAccount && (
          <span
            className={styles.metric}
            title={`${mainAccount.group_id} - ${mainAccount.reason.replaceAll("_", " ")}`}
          >
            {t("Account")} <strong>{mainAccount.account_name}</strong>
          </span>
        )}
        {(
          [
            // The first element identifies the metric; the last is its label.
            ["Tokens", summary.tokens, t("Chat usage"), t("Tokens")],
            ["Context", contextLabel, t("Context usage"), t("Context")],
            [
              "Cost",
              peerAmount ?? summary.cost,
              t("Chat usage"),
              peerAmount ? t("Peer cost") : t("Cost"),
            ],
          ] as const
        )
          .filter(
            ([label]) =>
              (debug || label !== "Tokens") &&
              (!hideExternalContext || label !== "Context"),
          )
          .map(([label, value, title, name]) => (
            <Popover
              key={label}
              open={detail === label}
              onOpenChange={(open) =>
                setDetail((current) =>
                  open ? label : current === label ? null : current,
                )
              }
            >
              <PopoverTrigger
                className={styles.metric}
                aria-label={
                  (label === "Cost" && peerCostDescription) ||
                  t("{{metric}} details", { metric: name })
                }
                title={
                  (label === "Cost" && peerCostDescription) ||
                  t("{{metric}}: {{value}}", { metric: name, value })
                }
              >
                {debug ? (
                  name
                ) : label === "Context" ? (
                  percent == null ? (
                    <CircleHalf aria-hidden />
                  ) : (
                    <svg
                      aria-hidden="true"
                      className={styles.contextRing}
                      viewBox="0 0 16 16"
                    >
                      <circle cx="8" cy="8" r="6" />
                      <circle
                        cx="8"
                        cy="8"
                        r="6"
                        pathLength="100"
                        strokeDasharray="100"
                        strokeDashoffset={
                          100 - Math.min(100, Math.max(0, percent))
                        }
                        transform="rotate(-90 8 8)"
                      />
                    </svg>
                  )
                ) : label === "Cost" && !peerAmount ? (
                  <CurrencyDollar aria-hidden />
                ) : null}{" "}
                {label === "Context" &&
                !debug &&
                !external &&
                tokens != null ? (
                  <span>
                    {Intl.NumberFormat(i18n.resolvedLanguage, {
                      minimumFractionDigits: 1,
                      maximumFractionDigits: 2,
                    }).format(tokens / 1000)}
                    k
                  </span>
                ) : (
                  <strong>
                    {label === "Cost" && !debug && !peerAmount
                      ? value.replace(/^\$/, "")
                      : value}
                  </strong>
                )}
              </PopoverTrigger>
              <PopoverPopup
                side="top"
                align="end"
                className={`${styles.popup} ${label === "Context" ? styles.contextPopup : ""}`}
              >
                <div className={styles.popupHeader}>
                  <PopoverTitle>{title}</PopoverTitle>
                  {label === "Context" && (
                    <HelpTip label={t("About context")}>
                      {external
                        ? t(
                            "Context occupancy reported by the external ACP Agent. Chat totals are in Usage.",
                          )
                        : t(
                            "Tokens in the latest main model request with reported usage. Chat totals are in Usage. The context limit depends on the model.",
                          )}
                      {!external &&
                        context.data?.context_breakdown &&
                        ` ${t("Prompt estimates divide input tokens in proportion to the measured characters in each category.")}`}
                      {!contextData?.context_window &&
                        ` ${
                          external
                            ? t(
                                "This external ACP Agent has not reported its current context window, so occupancy is unavailable.",
                              )
                            : t(
                                "This model has not provided a context limit, so its used percentage is unavailable.",
                              )
                        }`}
                      {` ${t("Cache rate is cache-read tokens divided by total input and output tokens. Missing cache-read counts leave the rate unavailable.")}`}
                    </HelpTip>
                  )}
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    aria-label={t("Refresh usage")}
                    title={t("Refresh usage")}
                    loading={usage.isFetching || context.isFetching}
                    onClick={() => {
                      void usage.refetch();
                      void context.refetch();
                      if (inspectionEnabled) void inspection.refetch();
                      if (receipt) void observed.refetch();
                      else if (debug && !guest) void activity.refetch();
                    }}
                  >
                    <ArrowClockwise />
                  </Button>
                </div>
                <ScrollArea
                  className={styles.popupScroll}
                  overscrollContain
                  ref={label === "Context" ? contextBody : undefined}
                >
                  <div className={styles.popupBody}>
                    {label === "Context" ? (
                      <div className={styles.contextStats}>
                        {peerTier && (
                          <p>{t("Peer tier: {{tier}}", { tier: peerTier })}</p>
                        )}
                        <ContextDetails
                          request={
                            external
                              ? peerCoverage?.context_breakdown
                                ? {
                                    thread_id: threadId,
                                    context_breakdown:
                                      peerCoverage.context_breakdown,
                                  }
                                : undefined
                              : acpContext === null
                                ? undefined
                                : liveTokens == null ||
                                    (liveRecordId != null &&
                                      liveRecordId ===
                                        context.data?.record_id &&
                                      liveTokens ===
                                        context.data?.latest_request_tokens)
                                  ? context.data
                                  : undefined
                          }
                          used={tokens}
                          capacity={contextData?.context_window}
                          onGroupOpen={() => {
                            // Keep this upward-opening popover at its natural resting height.
                            const body = contextBody.current;
                            if (body && !body.style.height) {
                              body.style.height = getComputedStyle(body).height;
                            }
                          }}
                          compact
                          cacheRate={summary.cache ?? "—"}
                        />
                      </div>
                    ) : (
                      <>
                        {label === "Cost" &&
                          (peerAmount ||
                            peerCoverage?.unknown_model_costs != null ||
                            peerCoverage?.cost_partial) && (
                            <section>
                              <strong>{t("Peer-reported session cost")}</strong>
                              {peerAmount && <p>{peerAmount}</p>}
                              {peerCoverage?.cost_partial && (
                                <p>{t("Peer cost is partial")}</p>
                              )}
                              {peerCoverage?.unknown_model_costs != null && (
                                <p>
                                  {t(
                                    "Unpriced peer model requests: {{count}}",
                                    {
                                      count: peerCoverage.unknown_model_costs,
                                    },
                                  )}
                                </p>
                              )}
                            </section>
                          )}
                        <UsageDetails usage={usage.data} />
                      </>
                    )}
                    <ErrorNotice
                      inline
                      error={
                        usage.error ||
                        context.error ||
                        (inspectionEnabled && inspection.error) ||
                        observed.error ||
                        (debug && activity.error)
                      }
                    />
                  </div>
                </ScrollArea>
              </PopoverPopup>
            </Popover>
          ))}
        {debug && (
          <span
            className={styles.metric}
            title={t("Elapsed time for the current or latest operation.")}
          >
            {active ? t("Working") : t("Time")}{" "}
            <strong>{elapsedTime(operation, now)}</strong>
          </span>
        )}
        {debug && (
          <span
            className={styles.metric}
            title={t(
              "Speed requested for this run. Changes apply next time. Actual speed depends on the provider.",
            )}
          >
            {t("Speed")}{" "}
            <strong>
              {modelControlMessage(speedLabel(capturedAgent?.fast), t)}
            </strong>
          </span>
        )}
        {debug &&
          capturedAgent?.reasoning_mode &&
          capturedAgent.reasoning_mode !== "default" && (
            <span
              className={styles.metric}
              title={t(
                "Reasoning mode requested for this run. Provider access may vary. Changes apply next time.",
              )}
            >
              {t("Mode")}{" "}
              <strong>
                {modelControlMessage(
                  reasoningModeLabel(capturedAgent.reasoning_mode),
                  t,
                )}
              </strong>
            </span>
          )}
        {stale && (
          <span className={styles.stale}>{t("Update unavailable")}</span>
        )}
      </div>
    </div>
  );
}
