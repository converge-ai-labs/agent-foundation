import { useTranslation } from "../i18n";
import { useId, useLayoutEffect, useRef, useState } from "react";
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
  continuationId,
  onEdit,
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
  continuationId?: string | null;
  onEdit?: (change: GoalEdit) => Promise<void>;
}) {
  const { t, i18n } = useTranslation();
  const [edit, setEdit] = useState<GoalEdit | null>(null);
  const [saving, setSaving] = useState(false);
  const [editError, setEditError] = useState<string>();
  const objectiveLabel = useId();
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
  const status = goal.status ?? "working";
  const iteration = goal.iteration ?? 0;
  const limit = goal.max_iterations ?? 10;
  const executing = ["working", "checking", "auditing"].includes(status);
  const waiting = status === "waiting";
  const active = executing || status === "suspended" || waiting;
  const preparing = executing && activity?.state === "preparing";
  const moving = executing && (preparing || activity?.state === "running");
  const incomplete = !active && status !== "verified";
  const revision = goal.revision ?? 1;
  const pendingUpdate =
    active &&
    goal.delivered_revision !== undefined &&
    goal.delivered_revision < revision;
  const beginEdit = () => {
    setEditError(undefined);
    setEdit({
      objective: goal.objective,
      expected_revision: revision,
      expected_goal_id: goal.goal_id,
      expected_continuation_id:
        waiting || status === "suspended" ? continuationId : undefined,
    });
  };
  const saveEdit = async (notify: boolean) => {
    if (!edit || !onEdit || saving || !edit.objective.trim()) return;
    setSaving(true);
    setEditError(undefined);
    try {
      await onEdit({ ...edit, notify });
      setEdit(null);
    } catch (error) {
      setEditError(
        error instanceof Error
          ? error.message
          : t("Could not save the objective."),
      );
    } finally {
      setSaving(false);
    }
  };
  const label = preparing ? t("Preparing") : labels[status];
  const phaseLabel =
    status === "checking" && !preparing && iteration > 0
      ? `${label} ${iteration}`
      : label;
  const Icon =
    status === "verified"
      ? Check
      : incomplete || status === "suspended"
        ? WarningCircle
        : Target;
  const tone =
    status === "error"
      ? "danger"
      : incomplete || status === "suspended"
        ? "warning"
        : status === "verified"
          ? "success"
          : "neutral";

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
    <Popover
      open={open}
      onOpenChange={(next) => {
        if (!next && !saving) {
          setEdit(null);
          setEditError(undefined);
        }
        onOpenChange?.(next);
      }}
    >
      <PopoverTrigger
        render={<Button variant="ghost" size="sm" />}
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
            <span className={styles.badge} data-tone={tone}>
              {phaseLabel}
            </span>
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
            {callout && (
              <>
                <h3>{callout.title}</h3>
                <p>{callout.detail}</p>
              </>
            )}
            {needsRestoreAudit && (
              <p>
                {t(
                  "A fresh review is required before completion can be confirmed.",
                )}
              </p>
            )}
          </div>
        )}
        <div className={styles.revision}>
          <span>{t("Revision {{revision}}", { revision })}</span>
          {pendingUpdate && <span role="status">{t("Update pending")}</span>}
          {active && onEdit && !edit && (
            <Button variant="ghost" size="sm" onClick={beginEdit}>
              {t("Edit objective")}
            </Button>
          )}
        </div>
        {active && onEdit && edit ? (
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void saveEdit(false);
            }}
          >
            <label htmlFor={objectiveLabel}>{t("Goal objective")}</label>
            <textarea
              id={objectiveLabel}
              className={styles.editor}
              rows={5}
              autoFocus
              disabled={saving}
              value={edit.objective}
              onChange={(event) =>
                setEdit({ ...edit, objective: event.target.value })
              }
            />
            {editError && <p role="alert">{editError}</p>}
            <div className={styles.editorActions}>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={saving}
                onClick={() => setEdit(null)}
              >
                {t("Cancel")}
              </Button>
              {waiting && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={saving || !edit.objective.trim()}
                  onClick={() => void saveEdit(true)}
                >
                  {t("Save & notify")}
                </Button>
              )}
              <Button
                type="submit"
                size="sm"
                loading={saving}
                disabled={saving || !edit.objective.trim()}
              >
                {t("Save")}
              </Button>
            </div>
          </form>
        ) : (
          <Objective key={goal.objective} text={goal.objective} />
        )}
        <dl className={styles.metrics}>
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

function Objective({ text }: { text: string }) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const textRef = useRef<HTMLParagraphElement>(null);
  const id = useId();

  useLayoutEffect(() => {
    const el = textRef.current;
    if (!el) return;
    const measure = () => {
      if (expanded) return;
      setOverflows(el.scrollHeight - el.clientHeight > 1);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text, expanded]);

  return (
    <div className={styles.objective}>
      <span className={styles.sectionLabel}>{t("Objective")}</span>
      <div className={styles.objectiveCard}>
        <p ref={textRef} id={id} data-expanded={expanded}>
          {text}
        </p>
        {(overflows || expanded) && (
          <button
            type="button"
            className={styles.expandToggle}
            aria-expanded={expanded}
            aria-controls={id}
            onClick={() => setExpanded((current) => !current)}
          >
            {expanded ? t("Show less") : t("Show more")}
          </button>
        )}
      </div>
    </div>
  );
}
