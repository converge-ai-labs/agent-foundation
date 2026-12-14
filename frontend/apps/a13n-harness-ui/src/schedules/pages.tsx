import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Link, Navigate, NavLink, useNavigate, useParams } from "react-router";
import { Button, SegmentedControl } from "a13n-ui";
import {
  ArrowLeft,
  ArrowRight,
  CalendarBlank,
  ChatCircle,
  Folder,
  Plus,
  Robot,
} from "@phosphor-icons/react";
import { BOT_THREAD_ID } from "../bot-identity";
import { Conversation } from "../conversations/conversation";
import { useThread } from "../conversations/queries";
import { useTranslation } from "../i18n";
import { ErrorNotice, PageHeader } from "../shell/ui";
import type { Profile } from "../shell/presence";
import row from "../shell/navigation-row.module.css";
import { result } from "../transport/client";
import { useProjects, useTransport } from "../transport/context";
import { ScheduleActions, ScheduleStatusLabel } from "./actions";
import { ScheduleEditor } from "./editor";
import { Cadence, fireTime, relativeFireTime } from "./format";
import {
  scheduleHref,
  useOccurrence,
  useOccurrences,
  useRefreshSchedules,
  useSchedule,
  useSchedules,
  useScheduleSummary,
  type Occurrence,
  type Schedule,
  type ScheduleStatus,
} from "./queries";
import styles from "./schedules.module.css";

export function ScheduleNavigation() {
  const { t } = useTranslation();
  const summary = useScheduleSummary().data;
  const attention = summary?.attention_count ?? 0;
  const unread = summary?.unread_count ?? 0;
  const running = summary?.running_count ?? 0;
  return (
    <NavLink
      to="/schedules"
      className={`${row.row} ${styles.navigation}`}
      aria-label={
        attention
          ? t("Schedules: {{count, number}} need attention", {
              count: attention,
            })
          : running
            ? t("Schedules: {{count, number}} running", { count: running })
            : unread
              ? t("Schedules: {{count, number}} unread", { count: unread })
              : undefined
      }
    >
      <CalendarBlank aria-hidden="true" />
      <span>{t("Schedules")}</span>
      {attention > 0 || running > 0 ? (
        <span
          className={styles.navDot}
          data-attention={attention > 0}
          aria-hidden="true"
        />
      ) : null}
    </NavLink>
  );
}

function When({
  instant,
  timezone,
  countdown = false,
}: {
  instant?: string | null;
  timezone?: string;
  countdown?: boolean;
}) {
  const { i18n, t } = useTranslation();
  if (!instant) return <span className={styles.secondary}>{t("None")}</span>;
  const locale = i18n.resolvedLanguage ?? i18n.language;
  const formatted = fireTime(instant, locale, timezone);
  const relative = countdown ? relativeFireTime(instant, locale) : null;
  if (!relative) {
    return (
      <time className={styles.time} dateTime={instant}>
        {formatted}
      </time>
    );
  }
  return (
    <span
      className={styles.nextStack}
      title={fireTime(instant, locale, timezone, true)}
    >
      <time className={styles.time} dateTime={instant}>
        {formatted}
      </time>
      <span className={styles.countdown}>{relative}</span>
    </span>
  );
}

function nextFire(schedule: Schedule) {
  return schedule.status === "enabled" ? schedule.next_at : null;
}

function chatHref(threadId: string) {
  return threadId === BOT_THREAD_ID
    ? "/bot"
    : `/threads/${encodeURIComponent(threadId)}`;
}

function Target({
  schedule,
  detail = false,
}: {
  schedule: Schedule;
  detail?: boolean;
}) {
  const { t } = useTranslation();
  const projects = useProjects();
  const { target, thread_title: title } = schedule;
  const thread = useThread(
    detail && target.mode === "thread" && target.thread_id !== BOT_THREAD_ID
      ? target.thread_id
      : "",
  );
  if (target.mode === "thread") {
    const bot = target.thread_id === BOT_THREAD_ID;
    const text = bot
      ? t("Bot")
      : thread.data?.thread.title || title || t("Existing chat");
    const icon = bot ? (
      <Robot size={13} className={styles.targetIcon} aria-hidden="true" />
    ) : (
      <ChatCircle size={13} className={styles.targetIcon} aria-hidden="true" />
    );
    return detail ? (
      <Link
        className={styles.target}
        data-mode="thread"
        to={chatHref(target.thread_id)}
      >
        {icon}
        <span>{text}</span>
      </Link>
    ) : (
      <span className={styles.target} data-mode="thread">
        {icon}
        <span>{text}</span>
      </span>
    );
  }
  const project = projects.data?.find(
    ({ project_id }) => project_id === target.project_id,
  );
  const projectName =
    project?.name ?? (target.project_id ? target.project_id : t("Projectless"));
  if (detail) {
    return (
      <span className={styles.target} data-mode="new_thread">
        <Folder size={13} className={styles.targetIcon} aria-hidden="true" />
        {project ? (
          <Link to={`/projects/${encodeURIComponent(project.project_id)}`}>
            {project.name}
          </Link>
        ) : (
          <span>{projectName}</span>
        )}
        <span className={styles.targetKind}>{t("New thread")}</span>
      </span>
    );
  }
  return (
    <span className={styles.targetStack}>
      <span className={styles.target} data-mode="new_thread">
        <Folder size={13} className={styles.targetIcon} aria-hidden="true" />
        <span>{projectName}</span>
      </span>
      <span className={styles.targetSublabel}>{t("New thread")}</span>
    </span>
  );
}

export function SchedulesPage() {
  const { t } = useTranslation();
  const [filter, setFilter] = useState<ScheduleStatus | "all">("all");
  const [creating, setCreating] = useState(false);
  const list = useSchedules(filter === "all" ? {} : { status: filter });
  const schedules = list.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <section className={styles.page}>
      <PageHeader
        title={t("Schedules")}
        description={t("Run a prompt on a cadence or at a specific time.")}
        actions={
          <Button onClick={() => setCreating(true)}>
            <Plus />
            {t("New schedule")}
          </Button>
        }
      />
      <SegmentedControl
        label={t("Schedule filter")}
        value={filter}
        onValueChange={(value) => {
          if (
            value === "enabled" ||
            value === "paused" ||
            value === "completed" ||
            value === "all"
          )
            setFilter(value);
        }}
        options={[
          { value: "all", label: t("All") },
          { value: "enabled", label: t("Active") },
          { value: "paused", label: t("Paused") },
          { value: "completed", label: t("Completed") },
        ]}
      />
      <ErrorNotice error={list.error} retry={() => void list.refetch()} />
      {list.isPending && (
        <p role="status" className={styles.secondary}>
          {t("Loading schedules…")}
        </p>
      )}
      {list.isSuccess && !schedules.length && (
        <div className={styles.empty}>
          <CalendarBlank size={24} aria-hidden="true" />
          <strong>{t("No schedules")}</strong>
          <p>{t("Create a schedule to run a prompt automatically.")}</p>
        </div>
      )}
      {!!schedules.length && (
        <div className={styles.list}>
          <div className={styles.listHeading} aria-hidden="true">
            <span>{t("Schedule")}</span>
            <span>{t("Cadence")}</span>
            <span>{t("Next fire")}</span>
            <span>{t("Target")}</span>
            <span>{t("Status")}</span>
            <span />
          </div>
          {schedules.map((schedule) => (
            <div key={schedule.schedule_id} className={styles.listRow}>
              <Link
                className={styles.name}
                to={scheduleHref(schedule.schedule_id)}
              >
                {schedule.name}
              </Link>
              <div className={styles.cadence}>
                <Cadence rule={schedule.rule} />
              </div>
              <div className={styles.next}>
                <When instant={nextFire(schedule)} countdown />
              </div>
              <div className={styles.targetCell}>
                <Target schedule={schedule} />
              </div>
              <ScheduleStatusLabel status={schedule.status} />
              <ScheduleActions schedule={schedule} />
            </div>
          ))}
        </div>
      )}
      {list.hasNextPage && (
        <Button
          variant="ghost"
          onClick={() => void list.fetchNextPage()}
          disabled={list.isFetchingNextPage}
        >
          {t("Show more")}
        </Button>
      )}
      {creating && <ScheduleEditor onClose={() => setCreating(false)} />}
    </section>
  );
}

function RunReason({ reason }: { reason?: string | null }) {
  const { t } = useTranslation();
  if (!reason) return null;
  const labels: Record<string, string> = {
    overlap: t("Previous work still active"),
    missed_deadline: t("Missed deadline"),
    interrupted: t("Interrupted"),
    target_invalid: t("Target unavailable"),
    steered: t("Delivered to the active Bot run"),
    submit_failed: t("Could not start"),
    consecutive_failures: t("Paused after five consecutive failures"),
    target_archived: t("Target chat archived"),
  };
  return labels[reason] ? (
    <span className={styles.secondary}>{labels[reason]}</span>
  ) : null;
}

function RunRow({
  occurrence,
  schedule,
}: {
  occurrence: Occurrence;
  schedule: Schedule;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const refresh = useRefreshSchedules();
  const unread = occurrence.revision > occurrence.read_revision;
  const mark = useMutation({
    mutationFn: () =>
      result(
        client.POST("/api/schedules/mark-read", {
          body: {
            occurrences: [
              {
                occurrence_id: occurrence.occurrence_id,
                revision: occurrence.revision,
              },
            ],
          },
        }),
      ),
    onSuccess: () => void refresh(),
  });
  const thread = occurrence.thread_id;
  const to =
    schedule.target.mode === "thread" && thread
      ? chatHref(thread)
      : scheduleHref(schedule.schedule_id, occurrence.occurrence_id);
  const linked =
    occurrence.status !== "skipped" ||
    !!thread ||
    !!occurrence.error_message ||
    unread;
  const content = (
    <>
      <span className={styles.readMarker}>
        {unread && (
          <span
            className={styles.unreadDot}
            role="img"
            aria-label={t("Unread")}
          />
        )}
      </span>
      <When instant={occurrence.due_at} />
      <span className={styles.trigger}>
        {occurrence.trigger === "manual" ? t("Manual") : t("Timer")}
      </span>
      <ScheduleStatusLabel status={occurrence.status} />
      <RunReason reason={occurrence.reason} />
      {linked && <ArrowRight className={styles.runArrow} aria-hidden="true" />}
    </>
  );
  return linked ? (
    <Link
      className={styles.runRow}
      to={to}
      onClick={() => {
        if (unread && schedule.target.mode === "thread" && thread)
          mark.mutate();
      }}
    >
      {content}
    </Link>
  ) : (
    <div className={styles.runRow}>{content}</div>
  );
}

export function SchedulePage() {
  const { t } = useTranslation();
  const { scheduleId = "" } = useParams();
  const navigate = useNavigate();
  const detail = useSchedule(scheduleId);
  const runs = useOccurrences(scheduleId);
  const schedule = detail.data;
  const history = runs.data?.pages.flatMap(({ items }) => items) ?? [];
  return (
    <section className={styles.page}>
      <Link className={styles.back} to="/schedules">
        <ArrowLeft />
        {t("Schedules")}
      </Link>
      <ErrorNotice error={detail.error} retry={() => void detail.refetch()} />
      {detail.isPending && <p role="status">{t("Loading schedule…")}</p>}
      {schedule && (
        <>
          <PageHeader
            title={schedule.name}
            actions={
              <>
                <ScheduleStatusLabel status={schedule.status} />
                <ScheduleActions
                  schedule={schedule}
                  quick
                  onDeleted={() => void navigate("/schedules")}
                />
              </>
            }
          />
          <RunReason reason={schedule.reason} />
          <dl className={styles.metadata}>
            <div>
              <dt>{t("Cadence")}</dt>
              <dd>
                <Cadence rule={schedule.rule} detail />
                {schedule.rule.kind === "once" && (
                  <When instant={schedule.rule.run_at} />
                )}
              </dd>
            </div>
            <div>
              <dt>{t("Next fire")}</dt>
              <dd>
                <When instant={nextFire(schedule)} countdown />
              </dd>
            </div>
            <div>
              <dt>{t("Target")}</dt>
              <dd>
                <Target schedule={schedule} detail />
              </dd>
            </div>
            {schedule.rule.kind !== "once" && (
              <>
                <div>
                  <dt>{t("Max runs")}</dt>
                  <dd>
                    {schedule.max_runs
                      ? t("{{completed, number}} / {{max, number}}", {
                          completed: schedule.run_count,
                          max: schedule.max_runs,
                        })
                      : t("No limit")}
                  </dd>
                </div>
                <div>
                  <dt>{t("Stop at")}</dt>
                  <dd>
                    <When instant={schedule.expires_at} />
                  </dd>
                </div>
              </>
            )}
          </dl>
          <section className={styles.prompt}>
            <h2>{t("Prompt")}</h2>
            <p>{schedule.prompt}</p>
          </section>
          <section className={styles.history}>
            <h2>{t("Runs")}</h2>
            <ErrorNotice error={runs.error} retry={() => void runs.refetch()} />
            {runs.isSuccess && !history.length && (
              <p className={styles.secondary}>{t("No runs yet")}</p>
            )}
            {history.map((occurrence) => (
              <RunRow
                key={occurrence.occurrence_id}
                occurrence={occurrence}
                schedule={schedule}
              />
            ))}
            {runs.hasNextPage && (
              <Button
                variant="ghost"
                onClick={() => void runs.fetchNextPage()}
                disabled={runs.isFetchingNextPage}
              >
                {t("Show more")}
              </Button>
            )}
          </section>
        </>
      )}
    </section>
  );
}

function ReadOccurrence({ occurrence }: { occurrence: Occurrence }) {
  const { client } = useTransport();
  const refresh = useRefreshSchedules();
  const { mutate } = useMutation({
    mutationFn: ({
      occurrence_id,
      revision,
    }: Pick<Occurrence, "occurrence_id" | "revision">) =>
      result(
        client.POST("/api/schedules/mark-read", {
          body: { occurrences: [{ occurrence_id, revision }] },
        }),
      ),
    onSuccess: () => void refresh(),
  });
  const { occurrence_id, revision, read_revision } = occurrence;
  useEffect(() => {
    if (revision <= read_revision) return;
    function observe() {
      if (document.visibilityState === "visible")
        mutate({ occurrence_id, revision });
    }
    observe();
    document.addEventListener("visibilitychange", observe);
    return () => document.removeEventListener("visibilitychange", observe);
  }, [mutate, occurrence_id, revision, read_revision]);
  return null;
}

export function ScheduledRunPage(props: {
  profile: Profile;
  unauthorized: () => void;
}) {
  const { t } = useTranslation();
  const { scheduleId = "", occurrenceId = "" } = useParams();
  const schedule = useSchedule(scheduleId);
  const occurrence = useOccurrence(scheduleId, occurrenceId);
  const value = occurrence.data;
  const threadId = value?.thread_id;
  const scopedThread = useThread(
    schedule.data?.target.mode === "new_thread" ? (threadId ?? "") : "",
  );
  const thread = scopedThread.data?.thread;
  if (
    value &&
    threadId &&
    schedule.data?.target.mode === "thread" &&
    threadId === schedule.data.target.thread_id
  )
    return (
      <>
        <ReadOccurrence occurrence={value} />
        <Navigate to={chatHref(threadId)} replace />
      </>
    );
  if (
    value &&
    threadId &&
    thread?.schedule_id === scheduleId &&
    thread.schedule_occurrence_id === occurrenceId
  )
    return (
      <>
        <ReadOccurrence occurrence={value} />
        <Conversation key={threadId} threadId={threadId} {...props} />
      </>
    );
  return (
    <section className={styles.page}>
      <Link className={styles.back} to={scheduleHref(scheduleId)}>
        <ArrowLeft />
        {schedule.data?.name ?? t("Schedules")}
      </Link>
      <ErrorNotice
        error={occurrence.error ?? schedule.error ?? scopedThread.error}
      />
      {value && (
        <>
          <PageHeader
            title={value.name_snapshot}
            actions={<ScheduleStatusLabel status={value.status} />}
          />
          {!threadId ? (
            <>
              <ReadOccurrence occurrence={value} />
              <p className={styles.secondary}>
                {t("No generated chat is available for this run.")}
              </p>
            </>
          ) : scopedThread.isFetching ? (
            <p role="status" className={styles.secondary}>
              {t("Loading chat…")}
            </p>
          ) : (
            !scopedThread.error && (
              <p className={styles.secondary}>
                {t("No generated chat is available for this run.")}
              </p>
            )
          )}
          <RunReason reason={value.reason} />
          {value.error_message && (
            <p className={styles.secondary}>{value.error_message}</p>
          )}
        </>
      )}
    </section>
  );
}
