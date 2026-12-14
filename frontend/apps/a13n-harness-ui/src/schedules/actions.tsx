import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Link } from "react-router";
import {
  Button,
  Dialog,
  DialogPopup,
  DialogTitle,
  Menu,
  MenuItem,
  MenuPopup,
  MenuSeparator,
  MenuTrigger,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
} from "a13n-ui";
import {
  CalendarBlank,
  Clock,
  DotsThree,
  Pause,
  PencilSimple,
  Play,
  Plus,
  Trash,
} from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { result } from "../transport/client";
import { useTransport } from "../transport/context";
import { ScheduleEditor } from "./editor";
import { Cadence, fireTime, relativeFireTime } from "./format";
import {
  scheduleHref,
  useRefreshSchedules,
  useScheduleSummary,
  useSchedules,
  type Occurrence,
  type Schedule,
} from "./queries";
import styles from "./schedules.module.css";

export function ScheduleActions({
  schedule,
  onDeleted,
  quick = false,
}: {
  schedule: Schedule;
  quick?: boolean;
  onDeleted?: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const refresh = useRefreshSchedules();
  const [dialog, setDialog] = useState<"edit" | "delete" | null>(null);
  const [stop, setStop] = useState(false);
  const completed = schedule.status === "completed";
  const params = { path: { schedule_id: schedule.schedule_id } };
  const action = useMutation({
    mutationFn: async (kind: "toggle" | "run" | "delete") => {
      if (kind === "toggle") {
        await result(
          client.PATCH("/api/schedules/{schedule_id}", {
            params,
            body: {
              expected_version: schedule.version,
              status: schedule.status === "enabled" ? "paused" : "enabled",
            },
          }),
        );
      } else if (kind === "run") {
        await result(
          client.POST("/api/schedules/{schedule_id}/run-now", { params }),
        );
      } else {
        const response = await client.DELETE("/api/schedules/{schedule_id}", {
          params: { ...params, query: { stop_active: stop } },
        });
        if (!response.response.ok) await result(Promise.resolve(response));
      }
      return kind;
    },
    onSettled: () => void refresh(),
    onSuccess: (kind) => {
      if (kind === "delete") {
        setDialog(null);
        onDeleted?.();
      }
    },
  });
  const enabled = schedule.status === "enabled";
  const toggleLabel = enabled ? t("Pause") : t("Enable");
  return (
    <div className={styles.rowActions}>
      {quick && !completed && (
        <div className={styles.quickActions}>
          <Button
            size="sm"
            variant="secondary"
            disabled={action.isPending}
            onClick={() => action.mutate("run")}
          >
            <Play />
            {t("Run now")}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={action.isPending}
            onClick={() => action.mutate("toggle")}
          >
            {enabled ? <Pause /> : <Play />}
            {toggleLabel}
          </Button>
        </div>
      )}
      <Menu>
        <MenuTrigger
          render={<Button variant="ghost" size="icon-sm" tooltip />}
          aria-label={t("Actions for {{name}}", { name: schedule.name })}
          disabled={action.isPending}
        >
          <DotsThree />
        </MenuTrigger>
        <MenuPopup align="end">
          {!completed && (
            <>
              <MenuItem
                className={quick ? styles.narrowAction : undefined}
                onClick={() => action.mutate("toggle")}
              >
                {enabled ? <Pause /> : <Play />}
                {toggleLabel}
              </MenuItem>
              <MenuItem
                className={quick ? styles.narrowAction : undefined}
                onClick={() => action.mutate("run")}
              >
                <Play />
                {t("Run now")}
              </MenuItem>
            </>
          )}
          <MenuItem
            onClick={() => {
              action.reset();
              setDialog("edit");
            }}
          >
            <PencilSimple />
            {t("Edit schedule")}
          </MenuItem>
          <MenuSeparator />
          <MenuItem
            onClick={() => {
              action.reset();
              setStop(false);
              setDialog("delete");
            }}
          >
            <Trash />
            {t("Delete schedule")}
          </MenuItem>
        </MenuPopup>
      </Menu>
      {dialog === "edit" && (
        <ScheduleEditor schedule={schedule} onClose={() => setDialog(null)} />
      )}
      <Dialog
        open={dialog === "delete"}
        onOpenChange={(open) => {
          if (!open && !action.isPending) setDialog(null);
        }}
      >
        <DialogPopup
          className={styles.dialog}
          closeProps={{ "aria-label": t("Close"), disabled: action.isPending }}
        >
          <DialogTitle>{t("Delete schedule")}</DialogTitle>
          <p>
            {schedule.target.mode === "new_thread"
              ? t(
                  "This stops future runs and removes the generated chats and run history.",
                )
              : t(
                  "This stops future runs and removes the run history. The attached chat stays.",
                )}
          </p>
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={stop}
              onChange={(e) => setStop(e.target.checked)}
            />
            {t("Stop the active run")}
          </label>
          <ErrorNotice error={action.error} inline />
          <div className={styles.dialogActions}>
            <Button
              variant="ghost"
              onClick={() => setDialog(null)}
              disabled={action.isPending}
            >
              {t("Cancel")}
            </Button>
            <Button
              variant="destructive"
              onClick={() => action.mutate("delete")}
              disabled={action.isPending}
            >
              {t("Delete schedule")}
            </Button>
          </div>
        </DialogPopup>
      </Dialog>
      {dialog !== "delete" && <ErrorNotice error={action.error} inline />}
    </div>
  );
}

export function ScheduleStatusLabel({
  status,
}: {
  status: Schedule["status"] | Occurrence["status"];
}) {
  const { t } = useTranslation();
  const labels = {
    enabled: t("Active"),
    paused: t("Paused"),
    completed: t("Completed"),
    dispatching: t("Starting"),
    running: t("Running"),
    suspended: t("Needs approval"),
    succeeded: t("Completed"),
    quiet: t("Quiet"),
    failed: t("Failed"),
    cancelled: t("Cancelled"),
    skipped: t("Skipped"),
  };
  return (
    <span className={styles.status} data-status={status}>
      {labels[status]}
    </span>
  );
}

export function AttachedSchedules({ threadId }: { threadId: string }) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const attached = useScheduleSummary().data?.by_thread_counts[threadId];
  const schedules = useSchedules({ thread_id: threadId }, open);
  if (!attached?.total_count && !creating && !open) return null;
  const next = attached?.next_at
    ? fireTime(attached.next_at, i18n.language)
    : null;
  const count = attached?.active_count ?? 0;
  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={<Button variant="ghost" size="sm" className={styles.pill} />}
          aria-label={t("Chat schedules: {{count, number}} active", { count })}
        >
          <CalendarBlank aria-hidden="true" />{" "}
          <span>{t("{{count, number}}", { count })}</span>
          {next && <span className={styles.pillTime}>{next}</span>}
        </PopoverTrigger>
        <PopoverPopup align="end" className={styles.popover}>
          <div className={styles.popoverHeading}>
            <PopoverTitle>{t("Chat schedules")}</PopoverTitle>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setOpen(false);
                setCreating(true);
              }}
            >
              <Plus />
              {t("Add schedule")}
            </Button>
          </div>
          <ErrorNotice error={schedules.error} inline />
          {schedules.data?.pages
            .flatMap((page) => page.items)
            .map((schedule) => (
              <div key={schedule.schedule_id} className={styles.attachedRow}>
                <div>
                  <div className={styles.attachedName}>
                    <Link to={scheduleHref(schedule.schedule_id)}>
                      {schedule.name}
                    </Link>
                    <ScheduleStatusLabel status={schedule.status} />
                  </div>
                  <div className={styles.attachedCadence}>
                    <Cadence rule={schedule.rule} compact />
                  </div>
                  {schedule.status === "enabled" && schedule.next_at && (
                    <div className={styles.attachedNext}>
                      <Clock size={12} aria-hidden="true" />
                      <time dateTime={schedule.next_at}>
                        {t("Next {{time}}", {
                          time: fireTime(
                            schedule.next_at,
                            i18n.resolvedLanguage ?? i18n.language,
                          ),
                        })}
                      </time>
                      {(() => {
                        const rel = relativeFireTime(
                          schedule.next_at,
                          i18n.resolvedLanguage ?? i18n.language,
                        );
                        return rel ? (
                          <span className={styles.countdown}>{rel}</span>
                        ) : null;
                      })()}
                    </div>
                  )}
                </div>
                <ScheduleActions schedule={schedule} />
              </div>
            ))}
          {schedules.hasNextPage && (
            <Button
              variant="ghost"
              onClick={() => void schedules.fetchNextPage()}
            >
              {t("Show more")}
            </Button>
          )}
        </PopoverPopup>
      </Popover>
      {creating && (
        <ScheduleEditor
          threadId={threadId}
          onClose={() => setCreating(false)}
        />
      )}
    </>
  );
}
