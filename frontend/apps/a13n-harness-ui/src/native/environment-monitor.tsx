import { useTranslation } from "../i18n";
import { useState, type ComponentProps } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ActivityIcon,
  ArrowClockwiseIcon,
  MagnifyingGlassPlusIcon,
  MagnifyingGlassMinusIcon,
} from "@phosphor-icons/react";
import {
  Button,
  ChoiceField,
  DisclosureSection,
  ModalFrame,
  Skeleton,
  StatusPill,
  type StatusPillVariant,
} from "a13n-ui";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { DebugOnly } from "../shell/debug";
import {
  Trend,
  bytes,
  percent,
  timeLabel,
  zoomRange,
  type ScaleKind,
  type TimeRange,
} from "./environment-trend";
import styles from "./environment-monitor.module.css";

const states: Record<Schema<"EnvironmentObservation">["status"], string> = {
  ready: "Sampling",
  waiting: "Waiting for a sample",
  not_started: "Not started",
  disabled: "Monitoring disabled",
  stale: "Stale sample",
  offline: "Offline",
  revoked: "Revoked",
};

const statusVariants: Record<
  Schema<"EnvironmentObservation">["status"],
  StatusPillVariant
> = {
  ready: "success",
  waiting: "neutral",
  not_started: "neutral",
  disabled: "neutral",
  stale: "warning",
  offline: "neutral",
  revoked: "danger",
};

export function EnvironmentMonitor({
  initialTargetId,
  iconOnly = false,
}: {
  initialTargetId?: string;
  iconOnly?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const title = t("Environment monitor");
  return (
    <ModalFrame
      open={open}
      onOpenChange={setOpen}
      size="xl"
      trigger={
        <Button
          type="button"
          variant="ghost"
          size={iconOnly ? "icon" : "sm"}
          title={title}
          aria-label={iconOnly ? title : undefined}
        >
          {iconOnly ? <ActivityIcon /> : t("Monitor")}
        </Button>
      }
      title={title}
      closeLabel={t("Close environment monitor")}
      description={t("Device resources - one hour of temporary history")}
    >
      {open && <MonitorContent initialTargetId={initialTargetId} />}
    </ModalFrame>
  );
}

export function MonitorContent({
  initialTargetId,
}: {
  initialTargetId?: string;
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [selected, select] = useState(initialTargetId);
  const [refreshInterval, setRefreshInterval] = useState(60000);
  const catalog = useQuery({
    queryKey: ["environment-monitoring"],
    queryFn: ({ signal }) =>
      result(client.GET("/api/environment-monitoring", { signal })),
    refetchInterval: refreshInterval || false,
    refetchOnWindowFocus: refreshInterval > 0,
    retry: false,
  });
  const environments = catalog.data?.environments ?? [];
  const id =
    environments.find((item) => item.id === selected)?.id ??
    environments[0]?.id;
  const detail = useQuery({
    queryKey: ["environment-metrics", id],
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/environment-monitoring/{target_id}", {
          params: { path: { target_id: id! } },
          signal,
        }),
      ),
    enabled: !!id,
    refetchInterval: refreshInterval || false,
    refetchOnWindowFocus: refreshInterval > 0,
    retry: false,
  });
  const observation = detail.data?.environment;
  const duplicateNames = new Set(
    environments
      .map((item) => item.name)
      .filter((name, index, list) => list.indexOf(name) !== index),
  );
  const deviceOptions = environments.map((item) => ({
    value: item.id,
    label: item.name,
    hint: duplicateNames.has(item.name)
      ? `${item.transport} · ${item.id.slice(-6)}`
      : item.transport,
  }));
  const fetching = catalog.isFetching || detail.isFetching;

  return (
    <div className={styles.monitor}>
      <ErrorNotice error={catalog.error ?? detail.error} />
      {catalog.isPending && (
        <div
          className={styles.loadingState}
          role="status"
          aria-label={t("Loading environments…")}
        >
          <div className={styles.loadingBar}>
            <Skeleton className="h-8 w-56 rounded-lg" />
            <Skeleton className="h-8 w-36 rounded-lg" />
          </div>
          <div className={styles.gauges}>
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
          </div>
          <div className={styles.chartGrid}>
            <Skeleton className="h-44 rounded-xl" />
            <Skeleton className="h-44 rounded-xl" />
          </div>
        </div>
      )}
      {catalog.data && (
        <>
          <div className={styles.controlBar}>
            <div className={styles.deviceGroup}>
              <ChoiceField
                hideLabel
                label={t("Device")}
                placeholder={t("No monitored devices")}
                value={id ?? ""}
                onValueChange={(next) => select(next)}
                disabled={!environments.length}
                className={styles.deviceSelect}
                options={deviceOptions}
              />
              {observation && (
                <div className={styles.statusCluster}>
                  <StatusPill variant={statusVariants[observation.status]}>
                    {t(states[observation.status])}
                  </StatusPill>
                  {observation.age_ms != null && (
                    <span className={styles.sampleAge}>
                      {t("Sample age {{seconds}}s", {
                        seconds: Math.floor(observation.age_ms / 1000),
                      })}
                    </span>
                  )}
                </div>
              )}
            </div>
            <div className={styles.refreshGroup}>
              <ChoiceField
                variant="filter"
                label={t("Auto-refresh")}
                value={String(refreshInterval)}
                onValueChange={(next) => setRefreshInterval(Number(next))}
                className={styles.refreshSelect}
                options={[
                  { value: "60000", label: t("Every 1m") },
                  { value: "0", label: t("Off") },
                ]}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("Refresh observations")}
                title={t("Refresh observations")}
                disabled={fetching}
                onClick={() => {
                  void catalog.refetch();
                  if (id) void detail.refetch();
                }}
              >
                <ArrowClockwiseIcon
                  className={fetching ? styles.spinning : undefined}
                />
              </Button>
            </div>
          </div>
          {catalog.data.omitted > 0 && (
            <p role="status" className={styles.statusBanner}>
              {t(
                "{{omitted}} Devices exceed the {{capacity}}-Device monitoring limit.",
                {
                  omitted: catalog.data.omitted,
                  capacity: catalog.data.capacity,
                },
              )}
            </p>
          )}
          {!environments.length && (
            <div className={styles.emptyCard}>
              <p>{t("No monitored devices")}</p>
              <p className={styles.note}>
                {t(
                  "Metrics are available for running envd runtimes. Opening this page won't start a runtime.",
                )}
              </p>
            </div>
          )}
        </>
      )}
      {id && detail.isPending && (
        <div
          className={styles.loadingState}
          role="status"
          aria-label={t("Loading observations…")}
        >
          <div className={styles.gauges}>
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
          </div>
          <div className={styles.chartGrid}>
            <Skeleton className="h-44 rounded-xl" />
            <Skeleton className="h-44 rounded-xl" />
          </div>
        </div>
      )}
      {observation && detail.data && (
        <Observation
          key={id}
          observation={observation}
          history={detail.data.history}
          resources={detail.data.resources ?? []}
          omittedRateSources={detail.data.omitted_rate_sources ?? 0}
          updatedAt={detail.dataUpdatedAt}
          refreshing={refreshInterval > 0}
        />
      )}
    </div>
  );
}

function ratioTone(percentage: number | null): "normal" | "warning" | "danger" {
  if (percentage == null) return "normal";
  if (percentage >= 95) return "danger";
  if (percentage >= 80) return "warning";
  return "normal";
}

function MeterBar({ percentage }: { percentage: number | null }) {
  const clamped =
    percentage == null ? 0 : Math.max(0, Math.min(100, percentage));
  return (
    <div className={styles.meterTrack} aria-hidden="true">
      <div
        className={styles.meterFill}
        data-tone={ratioTone(percentage)}
        style={{ width: `${clamped}%` }}
      />
    </div>
  );
}

function Observation({
  observation: env,
  history,
  resources,
  omittedRateSources,
  updatedAt,
  refreshing,
}: {
  observation: Schema<"EnvironmentObservation">;
  history: Schema<"HistoryPoint">[];
  resources: Schema<"ResourceHistory">[];
  omittedRateSources: number;
  updatedAt: number;
  refreshing: boolean;
}) {
  const { t } = useTranslation();
  const [view, setView] = useState("overview");
  const [duration, setDuration] = useState(15);
  const [fixedRange, setFixedRange] = useState<TimeRange | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);
  const latest = updatedAt / 60000;
  const range = fixedRange ?? { start: latest - duration, end: latest };
  const selectRange = (next: TimeRange | null) => {
    setFixedRange(next);
    setCursor(null);
  };
  const chartProps = {
    range,
    cursor,
    onCursor: setCursor,
    onZoom: selectRange,
  };
  const sample = env.sample;
  const system = sample?.system;
  const info = env.system_info;
  const roots = env.roots ?? [];
  const filesystems = [
    ...Object.entries(sample?.filesystems ?? {}),
    ...Object.entries(sample?.local_filesystems?.filesystems ?? {}).map(
      ([name, value]) => [`Filesystem ${name}`, value] as const,
    ),
  ];
  const memory =
    system?.memory_total_bytes != null && system.memory_available_bytes != null
      ? system.memory_total_bytes - system.memory_available_bytes
      : null;
  const memoryPercent =
    memory != null &&
    system?.memory_total_bytes != null &&
    system.memory_total_bytes > 0
      ? (memory / system.memory_total_bytes) * 100
      : null;
  const cpuPercent = system?.cpu_busy_percent ?? null;
  const cgroupCurrent = sample?.cgroup_v2?.memory_current_bytes ?? null;
  const cgroupLimit =
    sample?.cgroup_v2?.memory_max?.kind === "limited"
      ? sample.cgroup_v2.memory_max.bytes
      : null;
  const cgroupPercent =
    cgroupCurrent != null && cgroupLimit != null && cgroupLimit > 0
      ? (cgroupCurrent / cgroupLimit) * 100
      : null;
  const hostSummary = [
    info?.os,
    info?.architecture,
    env.transport,
    env.sample_interval_ms != null
      ? `${env.sample_interval_ms / 1000}s`
      : undefined,
  ]
    .filter(Boolean)
    .join(" · ");

  const views = [
    { value: "overview", label: t("Overview") },
    { value: "network", label: t("Network") },
    { value: "storage", label: t("Storage") },
    { value: "daemon", label: t("Envd") },
  ] as const;

  return (
    <>
      <div className={styles.gauges}>
        <div className={styles.kpiCard}>
          <div className={styles.kpiTop}>
            <span className={styles.kpiLabel}>{t("System CPU")}</span>
            <strong className={styles.kpiValue}>{percent(cpuPercent)}</strong>
          </div>
          <MeterBar percentage={cpuPercent} />
          <div className={styles.kpiFoot}>
            <span>
              {t("{{count}} logical CPUs", {
                count: system?.logical_cpu_count ?? "—",
              })}
            </span>
          </div>
        </div>
        <div className={styles.kpiCard}>
          <div className={styles.kpiTop}>
            <span className={styles.kpiLabel}>{t("System memory used")}</span>
            <strong className={styles.kpiValue}>{bytes(memory)}</strong>
          </div>
          <MeterBar percentage={memoryPercent} />
          <div className={styles.kpiFoot}>
            <span>
              {t("of {{total}}", { total: bytes(system?.memory_total_bytes) })}
            </span>
            {memoryPercent != null && (
              <span className={styles.kpiPercent}>
                {percent(memoryPercent)}
              </span>
            )}
          </div>
        </div>
        {sample?.cgroup_v2 && (
          <div className={styles.kpiCard}>
            <div className={styles.kpiTop}>
              <span className={styles.kpiLabel}>{t("Cgroup memory")}</span>
              <strong className={styles.kpiValue}>
                {bytes(cgroupCurrent)}
              </strong>
            </div>
            <MeterBar percentage={cgroupPercent} />
            <div className={styles.kpiFoot}>
              <span>
                {sample.cgroup_v2.memory_max?.kind === "unlimited"
                  ? t("Unlimited")
                  : cgroupLimit != null
                    ? t("Limit {{limit}}", { limit: bytes(cgroupLimit) })
                    : t("Limit unavailable")}
              </span>
              {cgroupPercent != null && (
                <span className={styles.kpiPercent}>
                  {percent(cgroupPercent)}
                </span>
              )}
            </div>
          </div>
        )}
      </div>

      <div className={styles.navBar}>
        <div
          role="group"
          aria-label={t("Resource view")}
          className={styles.viewTabs}
        >
          {views.map((item) => (
            <button
              key={item.value}
              type="button"
              className={styles.viewTab}
              aria-pressed={view === item.value}
              onClick={() => setView(item.value)}
            >
              {item.label}
            </button>
          ))}
        </div>
        {view !== "daemon" && (
          <div className={styles.timeControls}>
            <div
              role="group"
              aria-label={t("Time range")}
              className={styles.rangePills}
            >
              {(
                [
                  [15, "15m", "Last 15 minutes"],
                  [60, "1h", "Last 1 hour"],
                ] as const
              ).map(([minutes, shortLabel, fullLabel]) => (
                <button
                  key={minutes}
                  type="button"
                  className={styles.rangePill}
                  aria-pressed={!fixedRange && duration === minutes}
                  title={t(fullLabel)}
                  onClick={() => {
                    setDuration(minutes);
                    selectRange(null);
                  }}
                >
                  {t(shortLabel)}
                </button>
              ))}
            </div>
            {fixedRange && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className={styles.liveReset}
                onClick={() => selectRange(null)}
              >
                {t("Back to live")}
              </Button>
            )}
            <div className={styles.zoomButtons}>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("Zoom in")}
                title={t("Zoom in")}
                disabled={range.end - range.start <= 2}
                onClick={() => selectRange(zoomRange(range, 0.5, latest))}
              >
                <MagnifyingGlassPlusIcon />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("Zoom out")}
                title={t("Zoom out")}
                disabled={range.end - range.start >= 60}
                onClick={() => selectRange(zoomRange(range, 2, latest))}
              >
                <MagnifyingGlassMinusIcon />
              </Button>
            </div>
          </div>
        )}
      </div>

      {view !== "daemon" && (
        <div className={styles.chartMeta}>
          <span className={styles.windowStamp}>
            {timeLabel(range.start)} – {timeLabel(range.end)} ·{" "}
            {Intl.DateTimeFormat().resolvedOptions().timeZone}
          </span>
          <span className={styles.liveIndicator}>
            <span
              aria-hidden="true"
              className={styles.liveDot}
              data-state={
                fixedRange ? "historical" : refreshing ? "live" : "paused"
              }
            />
            {fixedRange
              ? t("Historical range")
              : refreshing
                ? t("Live - auto-refreshing")
                : t("Refresh paused")}
          </span>
        </div>
      )}

      {view === "overview" && (
        <div className={styles.sectionStack}>
          <div className={styles.chartGrid}>
            <Trend
              {...chartProps}
              title={t("System CPU")}
              metric="cpu_busy_percent"
              scale="percent"
              history={history}
              format={percent}
            />
            <Trend
              {...chartProps}
              title={t("System memory used")}
              metric="memory_used_bytes"
              scale="bytes"
              history={history}
              format={bytes}
            />
            {history.some((point) => point.cgroup_memory_bytes != null) && (
              <div className={styles.fullSpan}>
                <Trend
                  {...chartProps}
                  wide
                  title={t("Cgroup memory")}
                  metric="cgroup_memory_bytes"
                  scale="bytes"
                  history={history}
                  format={bytes}
                />
              </div>
            )}
          </div>
          <MetricList
            title={t("Runtime memory")}
            values={[
              [t("Wired"), bytes(system?.memory_wired_bytes)],
              [t("Compressed"), bytes(system?.memory_compressed_bytes)],
              [t("Swap used"), bytes(system?.swap_used_bytes)],
              [t("Swap capacity"), bytes(system?.swap_total_bytes)],
              [
                t("Committed", { context: "memory" }),
                bytes(system?.commit_total_bytes),
              ],
              [t("Commit limit"), bytes(system?.commit_limit_bytes)],
              [t("System cache"), bytes(system?.memory_cache_bytes)],
            ].filter(([, value]) => value !== "—")}
          />
          <MetricList
            title={t("System counts")}
            values={[
              [t("Processes"), count(system?.process_count)],
              [t("Threads"), count(system?.thread_count)],
              [t("Handles"), count(system?.handle_count)],
              [t("Cgroup tasks"), count(sample?.cgroup_v2?.pids_current)],
            ].filter(([, value]) => value !== "—")}
          />
        </div>
      )}

      {view === "network" && (
        <div className={styles.sectionStack}>
          <ResourceRates
            kind="network"
            resources={resources}
            chartProps={chartProps}
          />
          <DisclosureSection title={t("Connections and totals")}>
            <div className={styles.sectionStack}>
              <MetricList
                title={t("Sockets")}
                values={[
                  ["TCP", count(sample?.connections?.tcp_total)],
                  ["UDP", count(sample?.connections?.udp_sockets)],
                  ...Object.entries(sample?.connections?.tcp_states ?? {}).map(
                    ([state, value]) => [
                      state.replaceAll("_", " "),
                      count(value),
                    ],
                  ),
                ]}
              />
              <Trend
                {...chartProps}
                wide
                title={t("TCP sockets")}
                metric="tcp_connections"
                scale="count"
                history={history}
                format={count}
              />
              <CounterTable sample={sample} kind="network" />
            </div>
          </DisclosureSection>
        </div>
      )}

      {view === "storage" && (
        <div className={styles.sectionStack}>
          <ResourceRates
            kind="disk"
            resources={resources}
            chartProps={chartProps}
          />
          {filesystems.length > 0 && (
            <section className={styles.resourceSection}>
              <div className={styles.sectionHeading}>
                <h3>{t("Filesystems")}</h3>
                <span className={styles.sectionNote}>
                  {t(
                    "Whole-filesystem capacity. Bind mounts and shared APFS space must not be summed.",
                  )}
                </span>
              </div>
              {sample?.local_filesystems?.truncated && (
                <p role="status" className={styles.statusBanner}>
                  {t("Local filesystem discovery reached its 16-volume limit.")}
                </p>
              )}
              <div className={styles.filesystems}>
                {filesystems.map(([name, fs]) => {
                  const total = fs.metrics?.total_bytes ?? 0;
                  const used = fs.metrics
                    ? Math.max(0, total - fs.metrics.free_bytes)
                    : 0;
                  const ratio = total > 0 ? (used / total) * 100 : null;
                  return (
                    <div key={name} className={styles.filesystemCard}>
                      <div className={styles.filesystemHeading}>
                        <strong>{name}</strong>
                        <span>
                          {t("{{available}} available / {{total}}", {
                            available: bytes(fs.metrics?.available_bytes),
                            total: bytes(fs.metrics?.total_bytes),
                          })}
                        </span>
                      </div>
                      {fs.metrics && total > 0 && (
                        <meter
                          className={styles.filesystemMeter}
                          data-tone={ratioTone(ratio)}
                          aria-label={t("{{name}} used capacity", { name })}
                          min={0}
                          max={total}
                          value={used}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          )}
          <DisclosureSection title={t("Disk totals")}>
            <CounterTable sample={sample} kind="disk" />
          </DisclosureSection>
        </div>
      )}

      {view === "daemon" && (
        <div className={styles.sectionStack}>
          <MetricList
            title={t("Runtime resources")}
            values={[
              [t("Sessions"), count(sample?.daemon?.sessions)],
              [t("Command groups"), count(sample?.daemon?.processes)],
              [t("File transfers"), count(sample?.daemon?.transfers)],
              [t("Connections"), count(sample?.daemon?.connections)],
              [
                t("Output buffer"),
                bytes(sample?.daemon?.retained_output_bytes),
              ],
            ]}
          />
          <p className={styles.note}>
            {t(
              "Running and detached sessions, command groups still running or cleaning up, active transfers, connections and saved output. Timed-out checks are shown as unavailable.",
            )}
          </p>
        </div>
      )}

      {omittedRateSources > 0 && (view === "network" || view === "storage") && (
        <p role="status" className={styles.statusBanner}>
          {t(
            "{{count}} sources exceed the history limit of 64 interfaces and 64 disks per Device.",
            { count: omittedRateSources },
          )}
        </p>
      )}

      <div className={styles.disclosures}>
        <DisclosureSection
          title={t("Device details")}
          summary={hostSummary || undefined}
        >
          <dl className={styles.detailGrid}>
            <div>
              <dt>{t("Device ID")}</dt>
              <dd className={styles.mono}>{env.id}</dd>
            </div>
            <div>
              <dt>{t("Transport")}</dt>
              <dd>{env.transport}</dd>
            </div>
            {info && (
              <div className={styles.detailWide}>
                <dt>{t("System")}</dt>
                <dd>
                  {[
                    info.os,
                    info.os_version,
                    info.architecture,
                    info.cpu_model,
                    info.kernel_version,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </dd>
              </div>
            )}
            <div className={styles.detailWide}>
              <dt>{t("Metrics collection")}</dt>
              <dd>
                {t(
                  "App collection: every {{collection}}s - native sampling: {{sampling}}",
                  {
                    collection: env.collection_interval_seconds ?? 60,
                    sampling:
                      env.sample_interval_ms == null
                        ? t("unavailable")
                        : t("every {{seconds}}s", {
                            seconds: env.sample_interval_ms / 1000,
                          }),
                  },
                )}
              </dd>
            </div>
            {roots.length > 0 && (
              <div className={styles.detailWide}>
                <dt>{t("Workspace roots")}</dt>
                <dd>
                  <ul className={styles.rootList}>
                    {roots.map((root) => (
                      <li key={root}>{root}</li>
                    ))}
                  </ul>
                </dd>
              </div>
            )}
          </dl>
          <p className={styles.note}>
            {t(
              "System and cgroup metrics cover the whole device, not a single run.",
            )}
          </p>
        </DisclosureSection>
        {sample && (
          <DebugOnly>
            <DisclosureSection title={t("Latest check")}>
              <p className={styles.note}>
                {t(
                  "Values use their original units and are shown separately for each device.",
                )}
              </p>
              <pre className={styles.rawPayload}>
                {JSON.stringify(
                  {
                    system: sample.system,
                    cgroup_v2: sample.cgroup_v2,
                    network: sample.network,
                    disks: sample.disks,
                    connections: sample.connections,
                    daemon: sample.daemon,
                    collection_duration_ms: sample.collection_duration_ms,
                  },
                  null,
                  2,
                )}
              </pre>
            </DisclosureSection>
          </DebugOnly>
        )}
      </div>
    </>
  );
}

const count = (value: number | null | undefined) =>
  value == null
    ? "—"
    : new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(
        value,
      );

function MetricList({ title, values }: { title: string; values: string[][] }) {
  if (!values.length) return null;
  return (
    <section className={styles.resourceSection}>
      <h3>{title}</h3>
      <dl className={styles.metricList}>
        {values.map(([label, value]) => (
          <div key={label} className={styles.metricItem}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

type ChartControls = Pick<
  ComponentProps<typeof Trend>,
  "range" | "cursor" | "onCursor" | "onZoom"
>;
const rateFields = {
  network: [
    ["received_bytes_per_second", "Receive", "bytes"],
    ["transmitted_bytes_per_second", "Transmit", "bytes"],
  ],
  disk: [
    ["read_bytes_per_second", "Read throughput", "bytes"],
    ["written_bytes_per_second", "Write throughput", "bytes"],
    ["read_operations_per_second", "Read operations", "count"],
    ["write_operations_per_second", "Write operations", "count"],
  ],
} as const satisfies Record<
  "network" | "disk",
  readonly (readonly [string, string, ScaleKind])[]
>;

function ResourceRates({
  kind,
  resources,
  chartProps,
}: {
  kind: "network" | "disk";
  resources: Schema<"ResourceHistory">[];
  chartProps: ChartControls;
}) {
  const { t } = useTranslation();
  const [selected, select] = useState("");
  const candidates = resources.filter((item) => item.kind === kind);
  const source =
    candidates.find((item) => item.name === selected) ?? candidates[0];
  const fields = rateFields[kind];
  return (
    <section className={styles.resourceSection}>
      <div className={styles.sourceHeader}>
        <ChoiceField
          variant="filter"
          label={kind === "network" ? t("Interface") : t("Disk")}
          placeholder={t("No observations")}
          value={source?.name ?? ""}
          onValueChange={(next) => select(next)}
          disabled={!source}
          className={styles.sourceSelect}
          options={candidates.map((item) => ({
            value: item.name,
            label: item.name,
          }))}
        />
        <span className={styles.sectionNote}>
          {t(
            "Rate between samples for the selected source. Other sources aren't added.",
          )}
        </span>
      </div>
      <div className={styles.chartGrid}>
        {fields.map(([key, label, scale]) => (
          <Trend
            key={key}
            {...chartProps}
            title={t(label)}
            metric="value"
            scale={scale}
            history={(source?.history ?? []).map((point) => ({
              minute: point.minute,
              segment: point.segment,
              value: point.rates[key],
            }))}
            format={(value) =>
              value == null
                ? "—"
                : `${scale === "count" ? count(value) : bytes(value)}/s`
            }
          />
        ))}
      </div>
    </section>
  );
}

function CounterTable({
  sample,
  kind,
}: {
  sample: Schema<"MetricsSample"> | null | undefined;
  kind: "network" | "disk";
}) {
  const { t } = useTranslation();
  const network = kind === "network";
  const rows = network
    ? Object.entries(sample?.network?.interfaces ?? {}).map(
        ([name, value]) => ({
          name,
          first: value.received_bytes,
          second: value.transmitted_bytes,
          count1: value.received_packets,
          count2: value.transmitted_packets,
        }),
      )
    : Object.entries(sample?.disks?.devices ?? {}).map(([name, value]) => ({
        name,
        first: value.read_bytes,
        second: value.written_bytes,
        count1: value.read_operations,
        count2: value.write_operations,
      }));
  const truncated = network
    ? sample?.network?.truncated
    : sample?.disks?.truncated;
  return (
    <section className={styles.resourceSection}>
      <div className={styles.sectionHeading}>
        <h3>{network ? t("Interface counters") : t("Disk counters")}</h3>
        <span className={styles.sectionNote}>
          {t("Running totals, not current rates.")}
        </span>
      </div>
      {truncated && (
        <p role="status" className={styles.statusBanner}>
          {t("Collection reached its 64-source limit.")}
        </p>
      )}
      {rows.length ? (
        <div className={styles.counterTable}>
          <table>
            <thead>
              <tr>
                <th scope="col">{network ? t("Interface") : t("Disk")}</th>
                <th scope="col">{network ? t("Received") : t("Read")}</th>
                <th scope="col">{network ? t("Transmitted") : t("Written")}</th>
                <th scope="col">{network ? t("RX packets") : t("Read ops")}</th>
                <th scope="col">
                  {network ? t("TX packets") : t("Write ops")}
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name}>
                  <th scope="row">{row.name}</th>
                  <td>{bytes(row.first)}</td>
                  <td>{bytes(row.second)}</td>
                  <td>{count(row.count1)}</td>
                  <td>{count(row.count2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className={styles.note}>
          {network
            ? t("No interface counters available.")
            : t("No disk counters available.")}
        </p>
      )}
    </section>
  );
}
