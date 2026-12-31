import { useTranslation } from "../i18n";
import { useLayoutEffect, useRef, useState, type Ref } from "react";
import {
  ArrowElbowDownLeft,
  Check,
  Target,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import {
  Button,
  LogoAnimation,
  Popover,
  PopoverClose,
  PopoverTrigger,
  PopoverPopup,
  PopoverTitle,
} from "a13n-ui";
import type { Schema } from "../transport/client";
import styles from "./goal-status.module.css";

export type GoalEdit = Schema<"ThreadGoalEdit">;

type GoalStatusName = NonNullable<Schema<"GoalView">["status"]>;
export type GoalDocumentMode = "edit" | "preview";

export function goalIsActive(status: GoalStatusName = "working") {
  return (
    status === "working" ||
    status === "checking" ||
    status === "auditing" ||
    status === "waiting" ||
    status === "suspended"
  );
}

export function useGoalPhase(
  goal: Schema<"GoalView">,
  activity?: Schema<"RootActivityView">,
) {
  const { t } = useTranslation();
  const status = goal.status ?? "working";
  const labels: Record<GoalStatusName, string> = {
    working: t("Working"),
    checking: t("Checking"),
    auditing: t("Reviewing"),
    suspended: t("Needs input"),
    waiting: t("Waiting for workers"),
    verified: t("Verified"),
    blocked: t("Blocked"),
    max_iterations: t("Not verified"),
    cancelled: t("Cancelled"),
    error: t("Not verified"),
    unverified_stop: t("Not verified"),
  };
  const active = goalIsActive(status);
  const executing = active && status !== "waiting" && status !== "suspended";
  const preparing = executing && activity?.state === "preparing";
  const moving = executing && (preparing || activity?.state === "running");
  const incomplete = !active && status !== "verified";
  const label = preparing ? t("Preparing") : labels[status];
  const iteration = goal.iteration ?? 0;
  const phaseLabel =
    status === "checking" && !preparing && iteration > 0
      ? `${label} ${iteration}`
      : label;
  const tone =
    status === "error"
      ? "danger"
      : incomplete || status === "suspended"
        ? "warning"
        : status === "verified"
          ? "success"
          : "neutral";
  return { status, active, moving, phaseLabel, tone, incomplete };
}

export function GoalPhaseBadge({
  label,
  tone,
}: {
  label: string;
  tone: string;
}) {
  return (
    <span className={styles.badge} data-tone={tone}>
      {label}
    </span>
  );
}

export function currentGoal(
  thread: Pick<Schema<"ThreadSummary">, "goal" | "root_activity"> | undefined,
  operation?: Schema<"RootOperationView">,
) {
  // Terminal receipts may outlive a cleared Goal. A matching live receipt is
  // authoritative, including a normal submission with no Goal.
  return thread?.root_activity.state !== "inactive" &&
    thread?.root_activity.receipt_id &&
    operation?.receipt.receipt_id === thread.root_activity.receipt_id
    ? operation.goal
    : thread?.goal;
}

function formatCompactTokens(count: number, locale?: string): string {
  if (count >= 1_000_000_000) {
    return `${Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(count / 1_000_000_000)}B`;
  }
  if (count >= 1_000_000) {
    return `${Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(count / 1_000_000)}M`;
  }
  if (count >= 1_000) {
    return `${Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(count / 1_000)}k`;
  }
  return Intl.NumberFormat(locale).format(count);
}

export function GoalStatus({
  goal,
  activity,
  external = false,
  className,
  open,
  onOpenChange,
  onUseObjective,
  autoFollowup,
  onCancelGoal,
  cancellingGoal = false,
  canEdit = false,
  onOpenDocument,
  triggerRef,
}: {
  goal: Schema<"GoalView">;
  activity?: Schema<"RootActivityView">;
  external?: boolean;
  className?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  onUseObjective?: () => void;
  autoFollowup?: boolean | null;
  onCancelGoal?: () => void;
  cancellingGoal?: boolean;
  canEdit?: boolean;
  onOpenDocument?: (mode: GoalDocumentMode) => void;
  triggerRef?: Ref<HTMLButtonElement>;
}) {
  const { t, i18n } = useTranslation();
  const { status, active, moving, phaseLabel, tone, incomplete } = useGoalPhase(
    goal,
    activity,
  );
  const iteration = goal.iteration ?? 0;
  const limit = goal.max_iterations ?? 10;
  const waiting = status === "waiting";
  const revision = goal.revision ?? 1;
  const delivered = goal.delivered_revision ?? 0;
  const delivery =
    delivered > 0 && revision > 1
      ? delivered === revision
        ? t("Received")
        : delivered < revision
          ? t("Agent on rev {{revision}}", { revision: delivered })
          : undefined
      : undefined;
  const Icon =
    status === "verified"
      ? Check
      : incomplete || status === "suspended"
        ? WarningCircle
        : Target;

  const callouts: Partial<
    Record<GoalStatusName, { title: string; detail: string }>
  > = {
    waiting: {
      title: t("Goal stays active"),
      detail:
        autoFollowup === false
          ? t(
              "Automatic follow-up is paused. Send a message to continue, or wait for a worker report.",
            )
          : t(
              "The Goal will continue when a worker sends an update. You can also send a message.",
            ),
    },
    suspended: {
      title: t("Your response is needed"),
      detail: t(
        "Respond to the pending request in the chat to continue this Goal.",
      ),
    },
    verified: {
      title: t("Verified by the Agent"),
      detail: t(
        "The Agent reported that the objective was met after its checks. This is same-Agent verification.",
      ),
    },
    blocked: {
      title: t("Blocked before verification"),
      detail: t(
        "The Agent ended Goal mode because further progress requires an external event, access, or your decision. A registered notification can continue the conversation in normal mode.",
      ),
    },
    max_iterations: {
      title: t("Completion not verified"),
      detail:
        limit <= 0
          ? t("Automatic follow-up checks are disabled.")
          : t("The follow-up check limit was reached."),
    },
    cancelled: {
      title: t("Stopped before verification"),
      detail: t("Execution was cancelled before completion was confirmed."),
    },
    error: {
      title: t("Completion not verified"),
      detail: t("Execution ended with an error. Review the error in the chat."),
    },
    unverified_stop: {
      title: t("Stopped without verification"),
      detail: t(
        "Execution stopped without confirming that the objective was met.",
      ),
    },
  };
  const callout = callouts[status];
  const needsRestoreAudit = Boolean(
    active && goal.needs_restore_audit && status !== "auditing",
  );

  const inputTokens = goal.input_tokens ?? 0;
  const outputTokens = goal.output_tokens ?? 0;
  const hasTokens = inputTokens > 0 || outputTokens > 0;
  const tokenDisplay = hasTokens
    ? t("{{input}} in · {{output}} out", {
        input: formatCompactTokens(inputTokens, i18n.resolvedLanguage),
        output: formatCompactTokens(outputTokens, i18n.resolvedLanguage),
      })
    : active && !waiting
      ? external
        ? t("After turn")
        : t("Pending")
      : t("Not reported");
  const tokenTitle = hasTokens
    ? inputTokens >= 1_000 || outputTokens >= 1_000
      ? t("{{input}} in · {{output}} out", {
          input: inputTokens.toLocaleString(i18n.resolvedLanguage),
          output: outputTokens.toLocaleString(i18n.resolvedLanguage),
        })
      : undefined
    : active && !waiting && external
      ? t("External ACP Agents report token usage after a turn finishes.")
      : undefined;

  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger
        render={<Button ref={triggerRef} variant="ghost" size="sm" />}
        className={
          className ? `${styles.trigger} ${className}` : styles.trigger
        }
        aria-label={t("Inspect Goal: {{label}}", { label: phaseLabel })}
        data-tone={tone}
      >
        {moving ? <LogoAnimation size={16} /> : <Icon aria-hidden="true" />}
        <span className={styles.name}>{t("Goal")}</span>
        <span className={styles.phase} role="status" aria-live="polite">
          <span className={styles.sep} aria-hidden="true">
            ·
          </span>
          {phaseLabel}
        </span>
      </PopoverTrigger>
      <PopoverPopup
        side="top"
        align="start"
        sideOffset={10}
        className={styles.popup}
      >
        <div className={styles.heading}>
          <div className={styles.titleGroup}>
            <PopoverTitle>{t("Goal")}</PopoverTitle>
            <GoalPhaseBadge label={phaseLabel} tone={tone} />
          </div>
          <PopoverClose
            render={<Button variant="ghost" size="icon-sm" />}
            className={styles.close}
            aria-label={t("Close Goal")}
          >
            <X />
          </PopoverClose>
        </div>
        {(callout || needsRestoreAudit) && (
          <div
            className={styles.callout}
            data-tone={callout ? tone : "warning"}
          >
            {callout && <h3>{callout.title}</h3>}
            <p>
              {callout?.detail ??
                t(
                  "A fresh review is required before completion can be confirmed.",
                )}
            </p>
          </div>
        )}
        <Objective
          text={goal.objective}
          onEdit={
            active && canEdit && onOpenDocument
              ? () => onOpenDocument("edit")
              : undefined
          }
          onPreview={
            onOpenDocument ? () => onOpenDocument("preview") : undefined
          }
        />
        <dl className={styles.metrics}>
          <div>
            <dt>{t("Revision")}</dt>
            <dd>
              {revision}
              {delivery && (
                <span className={styles.delivery}> · {delivery}</span>
              )}
            </dd>
          </div>
          <div>
            <dt>{t("Follow-up checks")}</dt>
            <dd data-muted={limit <= 0 ? "true" : undefined}>
              {limit > 0 ? `${iteration} / ${limit}` : t("Disabled")}
            </dd>
          </div>
          <div>
            <dt>{t("Tokens")}</dt>
            <dd data-muted={!hasTokens ? "true" : undefined} title={tokenTitle}>
              {tokenDisplay}
            </dd>
          </div>
        </dl>
        {waiting && onCancelGoal && (
          <div className={styles.footer}>
            <Button
              variant="outline"
              size="sm"
              className={styles.reuse}
              disabled={cancellingGoal}
              loading={cancellingGoal}
              onClick={onCancelGoal}
            >
              {t("End Goal")}
            </Button>
          </div>
        )}
        {!active && onUseObjective && (
          <div className={styles.footer}>
            <PopoverClose
              render={<Button variant="outline" size="sm" />}
              className={styles.reuse}
              onClick={onUseObjective}
            >
              <ArrowElbowDownLeft />
              {t("Use objective in composer")}
            </PopoverClose>
          </div>
        )}
      </PopoverPopup>
    </Popover>
  );
}

function Objective({
  text,
  onEdit,
  onPreview,
}: {
  text: string;
  onEdit?: () => void;
  onPreview?: () => void;
}) {
  const { t } = useTranslation();
  const [overflows, setOverflows] = useState(false);
  const textRef = useRef<HTMLParagraphElement>(null);

  useLayoutEffect(() => {
    const el = textRef.current;
    if (!el) return;
    const measure = () => setOverflows(el.scrollHeight - el.clientHeight > 1);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text]);

  return (
    <div className={styles.objective}>
      <div className={styles.objectiveHeading}>
        <span className={styles.sectionLabel}>{t("Objective")}</span>
        {onEdit && (
          <PopoverClose
            render={<Button variant="ghost" size="sm" />}
            onClick={onEdit}
          >
            {t("Edit objective")}
          </PopoverClose>
        )}
      </div>
      <div className={styles.objectiveCard}>
        <p ref={textRef}>{text}</p>
        {overflows && onPreview && (
          <PopoverClose
            render={<Button variant="ghost" size="sm" />}
            className={styles.readFull}
            onClick={onPreview}
          >
            {t("Read full objective")}
          </PopoverClose>
        )}
      </div>
    </div>
  );
}
