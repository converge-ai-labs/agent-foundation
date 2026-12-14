import { useEffect, useState, type FormEvent } from "react";
import { useInfiniteQuery, useMutation, useQuery } from "@tanstack/react-query";
import {
  Button,
  Dialog,
  DialogPopup,
  DialogTitle,
  Input,
  SegmentedControl,
} from "a13n-ui";
import { Repeat } from "@phosphor-icons/react";
import { BOT_THREAD_ID } from "../bot-identity";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import { result, type Schema } from "../transport/client";
import { useProjects, useSelectors, useTransport } from "../transport/context";
import { describeCron, fireTime } from "./format";
import { useRefreshSchedules, type Rule, type Schedule } from "./queries";
import styles from "./schedules.module.css";

function localDateTime(instant?: string | null) {
  if (!instant) return "";
  const date = new Date(instant);
  date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
  return date.toISOString().slice(0, 16);
}

const intervalUnits = { hours: 3600, minutes: 60, seconds: 1 } as const;
type IntervalUnit = keyof typeof intervalUnits;

function exactIntervalUnit(seconds: number): IntervalUnit {
  return seconds % intervalUnits.hours === 0
    ? "hours"
    : seconds % intervalUnits.minutes === 0
      ? "minutes"
      : "seconds";
}

export function ScheduleEditor({
  schedule,
  threadId,
  onClose,
}: {
  schedule?: Schedule;
  threadId?: string;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { client } = useTransport();
  const refresh = useRefreshSchedules();
  const existing =
    schedule?.target.mode === "thread" ? schedule.target.thread_id : threadId;
  const target =
    schedule?.target.mode === "new_thread" ? schedule.target : undefined;
  const initial = schedule?.rule;
  const [mode, setMode] = useState<"new_thread" | "thread">(
    existing ? "thread" : "new_thread",
  );
  const [chat, setChat] = useState(existing ?? "");
  const [chatQuery, setChatQuery] = useState("");
  const [project, setProject] = useState(target?.project_id ?? "");
  const [agent, setAgent] = useState(target?.agent_id ?? "");
  const [model, setModel] = useState(target?.model_id ?? "");
  const [name, setName] = useState(schedule?.name ?? "");
  const [prompt, setPrompt] = useState(schedule?.prompt ?? "");
  const [kind, setKind] = useState<Rule["kind"]>(initial?.kind ?? "cron");
  const [cron, setCron] = useState(
    initial?.kind === "cron" ? initial.expression : "0 9 * * 1-5",
  );
  const [timezone, setTimezone] = useState(
    initial?.kind === "cron" ? (initial.timezone ?? "") : "",
  );
  const initialSeconds =
    initial?.kind === "interval" ? initial.interval_seconds : 3600;
  const [unit, setUnit] = useState<IntervalUnit>(() =>
    exactIntervalUnit(initialSeconds),
  );
  const [interval, setInterval] = useState(() =>
    String(initialSeconds / intervalUnits[exactIntervalUnit(initialSeconds)]),
  );
  const intervalSeconds = Number(interval) * intervalUnits[unit];
  const [once, setOnce] = useState(
    initial?.kind === "once" ? localDateTime(initial.run_at) : "",
  );
  const [maxRuns, setMaxRuns] = useState(schedule?.max_runs?.toString() ?? "");
  const [expires, setExpires] = useState(localDateTime(schedule?.expires_at));
  const [lateness, setLateness] = useState(
    String(schedule?.max_lateness_seconds ?? 300),
  );
  const projects = useProjects();
  const selectors = useSelectors();
  const chats = useInfiniteQuery({
    enabled: mode === "thread" && !threadId,
    queryKey: ["schedules", "target-chats", chatQuery],
    initialPageParam: null as string | null,
    queryFn: ({ signal, pageParam }) =>
      result(
        client.GET("/api/threads", {
          signal,
          params: {
            query: {
              query: chatQuery.trim() || null,
              cursor: pageParam,
              limit: 50,
            },
          },
        }),
      ),
    getNextPageParam: (page) => page.next_cursor,
  });
  const eligibleChats =
    chats.data?.pages
      .flatMap((page) => page.threads)
      .filter(
        (item) =>
          !item.archived &&
          item.role !== "worker" &&
          !item.memory_scope &&
          !item.app_id &&
          !item.schedule_id &&
          !item.parent_thread_id &&
          !["live", "memory", "app", "bot"].includes(
            item.configuration.agent_source.kind,
          ),
      ) ?? [];
  const [inputVersion, setInputVersion] = useState(0);
  const [readyVersion, setReadyVersion] = useState(-1);
  const rule: Rule | null =
    kind === "cron"
      ? cron.trim()
        ? { kind, expression: cron.trim(), timezone: timezone.trim() || null }
        : null
      : kind === "interval"
        ? Number.isSafeInteger(Number(interval)) &&
          Number.isSafeInteger(intervalSeconds) &&
          intervalSeconds >= 60
          ? { kind, interval_seconds: intervalSeconds }
          : null
        : once && Number.isFinite(new Date(once).getTime())
          ? { kind, run_at: new Date(once).toISOString() }
          : null;
  const validScheduleRule = rule !== null;
  useEffect(() => {
    const timer = window.setTimeout(() => setReadyVersion(inputVersion), 280);
    return () => window.clearTimeout(timer);
  }, [inputVersion]);
  const preview = useQuery({
    queryKey: ["schedule-preview", rule],
    enabled: validScheduleRule && inputVersion === readyVersion,
    retry: false,
    queryFn: ({ signal }) =>
      result(
        client.POST("/api/schedules/preview", {
          signal,
          body: { rule: rule! },
        }),
      ),
  });
  const selectedAgent = selectors.data?.agents.find(
    (item) => item.agent_id === agent,
  );
  const save = useMutation({
    mutationFn: (body: Schema<"ScheduleCreate">) =>
      schedule
        ? result(
            client.PATCH("/api/schedules/{schedule_id}", {
              params: { path: { schedule_id: schedule.schedule_id } },
              body: { ...body, expected_version: schedule.version },
            }),
          )
        : result(client.POST("/api/schedules", { body })),
    onSuccess: () => {
      void refresh();
      onClose();
    },
    onError: () => void refresh(),
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!rule || !name.trim() || !prompt.trim() || (mode === "thread" && !chat))
      return;
    save.mutate({
      name: name.trim(),
      prompt: prompt.trim(),
      target:
        mode === "thread"
          ? { mode, thread_id: chat }
          : {
              mode,
              project_id: project || null,
              agent_id: agent || null,
              model_id:
                selectedAgent?.kind === "acp_agent" ? null : model || null,
            },
      rule,
      max_runs: kind === "once" || !maxRuns ? null : Number(maxRuns),
      expires_at:
        kind === "once" || !expires ? null : new Date(expires).toISOString(),
      max_lateness_seconds: Number(lateness),
    });
  }
  const touchRule = () => setInputVersion((value) => value + 1);
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !save.isPending) onClose();
      }}
    >
      <DialogPopup
        className={styles.dialog}
        closeProps={{ "aria-label": t("Close"), disabled: save.isPending }}
      >
        <DialogTitle>
          {schedule ? t("Edit schedule") : t("New schedule")}
        </DialogTitle>
        <form className={styles.form} onSubmit={submit}>
          <label>
            {t("Name")}
            <Input
              required
              maxLength={256}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            {t("Prompt")}
            <textarea
              required
              maxLength={65536}
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
            />
          </label>
          <fieldset>
            <legend>{t("Target")}</legend>
            {!threadId && !schedule && (
              <SegmentedControl
                label={t("Target")}
                value={mode}
                onValueChange={(value) => {
                  if (value === "thread" || value === "new_thread")
                    setMode(value);
                }}
                options={[
                  { value: "new_thread", label: t("New thread") },
                  { value: "thread", label: t("Existing chat") },
                ]}
              />
            )}
            {mode === "thread" ? (
              threadId ? (
                <p>{t("This chat")}</p>
              ) : (
                <>
                  <label>
                    {t("Find a chat")}
                    <Input
                      type="search"
                      value={chatQuery}
                      onChange={(e) => setChatQuery(e.target.value)}
                    />
                  </label>
                  <label>
                    {t("Chat")}
                    <select
                      required
                      value={chat}
                      onChange={(e) => setChat(e.target.value)}
                    >
                      <option value="">{t("Select a chat")}</option>
                      <option value={BOT_THREAD_ID}>{t("Bot")}</option>
                      {chat &&
                        chat !== BOT_THREAD_ID &&
                        !eligibleChats.some(
                          (item) => item.thread_id === chat,
                        ) && <option value={chat}>{chat}</option>}
                      {eligibleChats.map((item) => (
                        <option key={item.thread_id} value={item.thread_id}>
                          {item.title || t("Untitled chat")}
                        </option>
                      ))}
                    </select>
                  </label>
                  {chats.hasNextPage && (
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => void chats.fetchNextPage()}
                    >
                      {t("Show more")}
                    </Button>
                  )}
                  <ErrorNotice error={chats.error} inline />
                </>
              )
            ) : (
              <>
                <label>
                  {t("Project")}
                  <select
                    value={project}
                    onChange={(e) => setProject(e.target.value)}
                  >
                    <option value="">{t("Without a project")}</option>
                    {projects.data?.map((item) => (
                      <option key={item.project_id} value={item.project_id}>
                        {item.name}
                      </option>
                    ))}
                  </select>
                </label>
                <div className={styles.fields}>
                  <label>
                    {t("Agent")}
                    <select
                      value={agent}
                      onChange={(e) => {
                        setAgent(e.target.value);
                        setModel("");
                      }}
                    >
                      <option value="">{t("Default")}</option>
                      {selectors.data?.agents.map((item) => (
                        <option key={item.agent_id} value={item.agent_id}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  {selectedAgent?.kind !== "acp_agent" && (
                    <label>
                      {t("Model")}
                      <select
                        value={model}
                        onChange={(e) => setModel(e.target.value)}
                      >
                        <option value="">{t("Default")}</option>
                        {selectors.data?.models?.map((item) => (
                          <option key={item.model_id} value={item.model_id}>
                            {item.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </div>
                <ErrorNotice error={projects.error ?? selectors.error} inline />
              </>
            )}
          </fieldset>
          <fieldset>
            <legend>{t("Cadence")}</legend>
            <SegmentedControl
              label={t("Cadence")}
              value={kind}
              onValueChange={(value) => {
                if (
                  value === "cron" ||
                  value === "interval" ||
                  value === "once"
                ) {
                  setKind(value);
                  touchRule();
                }
              }}
              options={[
                { value: "cron", label: t("Cron") },
                { value: "interval", label: t("Interval") },
                { value: "once", label: t("One-time") },
              ]}
            />
            {kind === "cron" && (
              <div className={styles.fields}>
                <label>
                  {t("Cron expression")}
                  <Input
                    required
                    maxLength={256}
                    value={cron}
                    onChange={(e) => {
                      setCron(e.target.value);
                      touchRule();
                    }}
                  />
                </label>
                <label>
                  {t("Timezone")}
                  <Input
                    maxLength={128}
                    value={timezone}
                    placeholder={t("Host local timezone")}
                    onChange={(e) => {
                      setTimezone(e.target.value);
                      touchRule();
                    }}
                  />
                </label>
              </div>
            )}
            {kind === "interval" && (
              <div className={styles.intervalFields}>
                <label>
                  {t("Every")}
                  <Input
                    type="number"
                    required
                    min={unit === "seconds" ? 60 : 1}
                    step={1}
                    value={interval}
                    onChange={(e) => {
                      setInterval(e.target.value);
                      touchRule();
                    }}
                  />
                </label>
                <label>
                  {t("Time unit")}
                  <select
                    value={unit}
                    onChange={(e) => {
                      const value = e.target.value;
                      if (
                        value === "hours" ||
                        value === "minutes" ||
                        value === "seconds"
                      )
                        setUnit(value);
                      touchRule();
                    }}
                  >
                    <option value="minutes">{t("Minutes")}</option>
                    <option value="hours">{t("Hours")}</option>
                    <option value="seconds">{t("Seconds")}</option>
                  </select>
                </label>
              </div>
            )}
            {kind === "once" && (
              <label>
                {t("Run at")}
                <Input
                  required
                  type="datetime-local"
                  value={once}
                  onChange={(e) => {
                    setOnce(e.target.value);
                    touchRule();
                  }}
                />
              </label>
            )}
            <div className={styles.preview} aria-live="polite">
              <div className={styles.previewTitle}>
                <strong>{t("Next fire times")}</strong>
                <span>{preview.data?.timezone}</span>
              </div>
              {preview.data?.rule.kind === "cron" &&
                (() => {
                  const summary = describeCron(
                    preview.data.rule.expression,
                    i18n.resolvedLanguage ?? "en",
                    t,
                  );
                  return summary ? (
                    <div
                      className={styles.previewCadence}
                      title={preview.data.rule.expression}
                    >
                      <Repeat
                        size={13}
                        className={styles.cadenceIcon}
                        data-kind="cron"
                        aria-hidden="true"
                      />
                      <span>{summary}</span>
                    </div>
                  ) : null;
                })()}
              {preview.error && <ErrorNotice error={preview.error} inline />}
              {preview.data?.fire_times.length ? (
                <ul>
                  {preview.data.fire_times.map((instant) => (
                    <li key={instant}>
                      <time dateTime={instant}>
                        {fireTime(
                          instant,
                          i18n.language,
                          preview.data.timezone,
                        )}
                      </time>
                    </li>
                  ))}
                </ul>
              ) : (
                !preview.error && (
                  <p>
                    {rule && preview.isFetching
                      ? t("Checking cadence…")
                      : t("Enter a valid cadence to preview fire times.")}
                  </p>
                )
              )}
            </div>
          </fieldset>
          {kind !== "once" && (
            <div className={styles.fields}>
              <label>
                {t("Max runs")}
                <Input
                  type="number"
                  min={1}
                  step={1}
                  value={maxRuns}
                  placeholder={t("No limit")}
                  onChange={(e) => setMaxRuns(e.target.value)}
                />
              </label>
              <label>
                {t("Stop at")}
                <Input
                  type="datetime-local"
                  value={expires}
                  onChange={(e) => setExpires(e.target.value)}
                />
              </label>
            </div>
          )}
          <details className={styles.advanced}>
            <summary>{t("Advanced")}</summary>
            <label>
              {t("Maximum lateness in seconds")}
              <Input
                type="number"
                required
                min={60}
                max={86400}
                step={1}
                value={lateness}
                onChange={(e) => setLateness(e.target.value)}
              />
            </label>
          </details>
          <ErrorNotice error={save.error} inline />
          <footer className={styles.dialogActions}>
            <Button
              type="button"
              variant="ghost"
              disabled={save.isPending}
              onClick={onClose}
            >
              {t("Cancel")}
            </Button>
            <Button
              type="submit"
              disabled={!validScheduleRule || !!preview.error || save.isPending}
            >
              {schedule ? t("Save changes") : t("Create schedule")}
            </Button>
          </footer>
        </form>
      </DialogPopup>
    </Dialog>
  );
}
