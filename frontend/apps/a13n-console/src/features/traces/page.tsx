import {
  BrandIcon,
  Button,
  Combobox,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxItem,
  ComboboxList,
  ComboboxPopup,
  FormField,
  Input,
  Popover,
  PopoverPopup,
  PopoverTrigger,
} from "a13n-ui";
import {
  CaretDownIcon,
  PlusIcon,
  PulseIcon,
  XIcon,
} from "@phosphor-icons/react";
import { keepPreviousData, skipToken, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ApiError } from "../../service-client";
import { useTranslation } from "react-i18next";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { data, type Schema } from "../../shared/api";
import {
  CollectionFooter,
  Empty,
  Pagination,
  Toolbar,
  useCursor,
} from "../../shared/collection";
import { ErrorNotice, Loading } from "../../shared/feedback";
import { Page } from "../../shared/page";
import {
  RefreshButton,
  TimeRangePicker,
  type RangeSelection,
} from "../../shared/time-range";
import { AnalyzeDialog, type TraceSelection } from "../findings/analyze-dialog";
import { useTraceBackend } from "./backend";
import { backendName, type TraceBackendType } from "./source-link";
import { TraceTable } from "./list-table";
import type { ObservationSort } from "./sorting";
import { useListCosts } from "./list-cost";
import {
  MetricFilter,
  MetricFilterSummary,
  type NumericRange,
} from "./range-filter";
import filterStyles from "../../shared/forms/filter-popover.module.css";
import styles from "./list.module.css";

const DAY = 86_400;
const timePresets = [DAY, 7 * DAY, 30 * DAY];
const defaultRange: RangeSelection = { preset: DAY };
// The Service selects its own `a13n.` attributes by ID, never by metadata.
const reservedAttributes = "a13n.";

/** A range linked from elsewhere, or the last 24 hours. */
function initialRange(params: URLSearchParams): RangeSelection {
  const from = params.get("from");
  if (!from) return defaultRange;
  const start = new Date(from),
    end = new Date(params.get("to") ?? Date.now());
  const duration = end.getTime() - start.getTime();
  return Number.isFinite(duration) &&
    duration > 0 &&
    duration <= 31 * DAY * 1000
    ? { start, end }
    : defaultRange;
}

interface MetadataRow {
  id: string;
  key: string;
  value: string;
}
function metadataRow(entry?: string): MetadataRow {
  const index = entry?.indexOf("=") ?? -1;
  return {
    id: crypto.randomUUID(),
    key: index === -1 ? (entry ?? "") : (entry?.slice(0, index) ?? ""),
    value: index === -1 ? "" : (entry?.slice(index + 1) ?? ""),
  };
}
function invalidMetadataKey(key: string) {
  // The first colon on the wire separates the key from the value.
  return key.includes(":");
}
/** Attributes a root on this page carries that a metadata filter may select. */
function selectableKeys(items: readonly Schema["Span"][]) {
  const keys = new Set<string>();
  for (const item of items)
    for (const [key, value] of Object.entries(item.attributes))
      if (
        !key.startsWith(reservedAttributes) &&
        !invalidMetadataKey(key) &&
        ["string", "number", "boolean"].includes(typeof value)
      )
        keys.add(key);
  return [...keys].sort();
}

export function TracesPage() {
  const { workspace } = useWorkspace(),
    { t } = useTranslation();
  const descriptor = useTraceBackend();
  if (descriptor.isPending) return <Loading variant="detail" page />;
  if (descriptor.error)
    return (
      <ErrorNotice
        error={descriptor.error}
        retry={() => void descriptor.refetch()}
      />
    );
  if (descriptor.data.type === null)
    return (
      <Page title={t("Traces")}>
        <Empty
          icon={<PulseIcon aria-hidden="true" />}
          title={t("Trace query disabled")}
          description={t(
            "Configure a trace query provider to inspect telemetry. Run execution is independent of trace query.",
          )}
        />
      </Page>
    );
  return (
    <TraceBrowser
      key={workspace.id + descriptor.data.type}
      backend={descriptor.data.type}
      queryableSince={descriptor.data.queryable_since}
    />
  );
}
function TraceBrowser({
  backend,
  queryableSince,
}: {
  backend: TraceBackendType;
  /** The earliest start the backend still finds; null when unbounded. */
  queryableSince: string | null;
}) {
  const { t, i18n } = useTranslation(),
    { workspace, basePath, can } = useWorkspace(),
    navigate = useNavigate(),
    [searchParams] = useSearchParams();
  const [selection, setSelection] = useState<TraceSelection>();
  const earliest = queryableSince ? new Date(queryableSince) : null;
  const [range, setRange] = useState(() => initialRange(searchParams)),
    [now, setNow] = useState(Date.now),
    [idQuery, setIdQuery] = useState(
      searchParams.get("session_id") ??
        searchParams.get("thread_id") ??
        searchParams.get("run_id") ??
        "",
    ),
    [metadataRows, setMetadataRows] = useState<MetadataRow[]>(() =>
      searchParams.getAll("metadata").map((entry) => metadataRow(entry)),
    );
  const [agentId, setAgentId] = useState(
    () => searchParams.get("agent_id") ?? "",
  );
  const [skillAvailable, setSkillAvailable] = useState(
    () => searchParams.get("skill_available") ?? "",
  );
  const [skillAccessed, setSkillAccessed] = useState(
    () => searchParams.get("skill_accessed") ?? "",
  );
  const [sort, setSort] = useState<ObservationSort>({
    field: "started",
    direction: "desc",
  });
  const [duration, setDuration] = useState<NumericRange>({ min: "", max: "" });
  const [cost, setCost] = useState<NumericRange>({ min: "", max: "" });
  const keyErrors = useMemo(() => {
    const seen = new Set<string>();
    return metadataRows.map((row) => {
      const key = row.key.trim();
      if (invalidMetadataKey(key))
        return t("Attribute names cannot contain a colon (:).");
      if (key && seen.has(key)) return t("Use each attribute name only once.");
      seen.add(key);
      return null;
    });
  }, [metadataRows, t]);
  const invalid = keyErrors.some(Boolean);
  const metadata = useMemo(() => {
    if (invalid) return null;
    return metadataRows
      .map((row) => [row.key.trim(), row.value.trim()])
      .filter(([key, value]) => key !== "" && value !== "")
      .map(([key, value]) => `${key}:${value}`);
  }, [metadataRows, invalid]);
  // Typed filters apply once the reader pauses; a picked range applies at once.
  const [typed, setTyped] = useState({
    id: idQuery,
    metadata,
    agentId,
    skillAvailable,
    skillAccessed,
  });
  useEffect(() => {
    const timer = setTimeout(
      () =>
        setTyped({
          id: idQuery,
          metadata,
          agentId,
          skillAvailable,
          skillAccessed,
        }),
      350,
    );
    return () => clearTimeout(timer);
  }, [idQuery, metadata, agentId, skillAvailable, skillAccessed]);
  // Pause immediately for an invalid draft, and resume only once the current
  // selectors have settled. A sort, refresh or page change must not send stale filters.
  const metadataReady =
    metadata !== null &&
    typed.metadata?.length === metadata.length &&
    metadata.every((selector, index) => selector === typed.metadata?.[index]);
  // A preset window ends now and never starts before the backend's retention.
  const lastSeconds = (seconds: number, end = now) => ({
    start: new Date(Math.max(end - seconds * 1000, earliest?.getTime() ?? 0)),
    end: new Date(end),
  });
  const shown = "preset" in range ? lastSeconds(range.preset) : range;
  const filters = {
    from: shown.start.toISOString(),
    to: shown.end.toISOString(),
    ...idFilters(typed.id),
    metadata: typed.metadata,
    agent_id: typed.agentId.trim(),
    skill_available: typed.skillAvailable,
    skill_accessed: typed.skillAccessed,
    sort,
    duration,
    cost,
    refresh: now,
  };
  const page = useCursor(filters);
  const list = useTraceList(filters, page.cursor, metadataReady);
  const knownKeys = useMemo(
    () => selectableKeys(list.data?.items ?? []),
    [list.data],
  );
  const scopeFilterCount = [
    agentId.trim(),
    skillAvailable,
    skillAccessed,
  ].filter(Boolean).length;
  const filtered =
    agentId !== "" ||
    skillAvailable !== "" ||
    skillAccessed !== "" ||
    idQuery !== "" ||
    metadata === null ||
    metadata.length > 0 ||
    duration.min !== "" ||
    duration.max !== "" ||
    cost.min !== "" ||
    cost.max !== "" ||
    !("preset" in range && range.preset === DAY);
  const metricFilters = { duration, cost };
  const hasMetrics = Boolean(
    duration.min || duration.max || cost.min || cost.max,
  );
  const canAnalyze = can("run") && can("write");
  const unsupported = !!idQuery.trim() || hasMetrics;
  const ready =
    metadataReady &&
    idQuery === typed.id &&
    agentId === typed.agentId &&
    skillAvailable === typed.skillAvailable &&
    skillAccessed === typed.skillAccessed &&
    list.isSuccess &&
    !list.isPlaceholderData &&
    list.data.items.length > 0;
  function updateMetrics(value: typeof metricFilters) {
    setDuration(value.duration);
    setCost(value.cost);
  }
  function clearFilters() {
    setRange(defaultRange);
    setNow(Date.now());
    setIdQuery("");
    setAgentId("");
    setSkillAvailable("");
    setSkillAccessed("");
    setMetadataRows([]);
    setDuration({ min: "", max: "" });
    setCost({ min: "", max: "" });
  }
  return (
    <Page
      title={t("Traces")}
      actions={
        canAnalyze && (
          <Button
            disabled={unsupported || !ready}
            aria-describedby={unsupported ? "analysis-filter-limit" : undefined}
            onClick={() =>
              setSelection({
                from: filters.from,
                to: filters.to,
                agentId: filters.agent_id,
                attributes: filters.metadata ?? [],
                skillAvailable: filters.skill_available,
                skillAccessed: filters.skill_accessed,
              })
            }
          >
            {t("Analyze traces")}
          </Button>
        )
      }
      titleAction={
        <span
          className={styles.providerChip}
          title={
            queryableSince
              ? `${t("Queryable since")} ${new Date(queryableSince).toLocaleDateString(i18n.resolvedLanguage, { dateStyle: "medium" })}`
              : undefined
          }
        >
          {t("by")} <BrandIcon identity={backend} size={13} />
          {backendName(backend)}
        </span>
      }
      description={t(
        "Inspect attempt telemetry, model calls, and tool execution.",
      )}
      toolbar={
        <>
          <Toolbar
            search={idQuery}
            onSearchChange={setIdQuery}
            searchLabel={t("Search by ID")}
            searchPlaceholder={t("Session, thread, or run ID")}
            filters={
              <>
                <TimeRangePicker
                  value={range}
                  presets={timePresets}
                  maxDays={31}
                  minSeconds={0}
                  precision="second"
                  earliest={earliest}
                  resolvePreset={(seconds) => lastSeconds(seconds, Date.now())}
                  onChange={(next) => {
                    setRange(next);
                    setNow(Date.now());
                  }}
                />
                <Popover>
                  <PopoverTrigger
                    render={
                      <Button
                        variant="outline"
                        type="button"
                        className={styles.filterTrigger}
                      />
                    }
                  >
                    <span className={styles.chipLabel}>
                      {t("Agent and Skills")}
                    </span>
                    {scopeFilterCount > 0 && (
                      <span className={styles.filterCount}>
                        {scopeFilterCount}
                      </span>
                    )}
                    <CaretDownIcon size={16} aria-hidden="true" />
                  </PopoverTrigger>
                  <PopoverPopup
                    aria-label={t("Agent and Skills")}
                    align="start"
                    className={`${styles.metadataPopup} ${filterStyles.popup}`}
                  >
                    <div className={styles.filterPopover}>
                      <FormField
                        label={t("Agent ID")}
                        description={t(
                          "Matches recorded Agent identity. Traces without this correlation are excluded.",
                        )}
                      >
                        <Input
                          value={agentId}
                          onChange={(event) => setAgentId(event.target.value)}
                          autoComplete="off"
                        />
                      </FormField>
                      <FormField
                        label={t("Available Skill")}
                        description={t(
                          "Exact recorded name, not a managed Skill ID. Only retained names match.",
                        )}
                      >
                        <Input
                          value={skillAvailable}
                          onChange={(event) =>
                            setSkillAvailable(event.target.value)
                          }
                          autoComplete="off"
                          maxLength={256}
                        />
                      </FormField>
                      <FormField
                        label={t("Accessed Skill")}
                        description={t(
                          "An observed read does not prove successful Skill use. All supplied filters must match.",
                        )}
                      >
                        <Input
                          value={skillAccessed}
                          onChange={(event) =>
                            setSkillAccessed(event.target.value)
                          }
                          autoComplete="off"
                          maxLength={256}
                        />
                      </FormField>
                    </div>
                  </PopoverPopup>
                </Popover>
                <MetadataFilter
                  rows={metadataRows}
                  keyErrors={keyErrors}
                  knownKeys={knownKeys}
                  onChange={setMetadataRows}
                />
                <MetricFilter value={metricFilters} onChange={updateMetrics} />
                {filtered && !hasMetrics && (
                  <Button type="button" variant="ghost" onClick={clearFilters}>
                    {t("Clear")}
                  </Button>
                )}
              </>
            }
            trailing={
              <RefreshButton
                pending={list.isFetching}
                onRefresh={() => setNow(Date.now())}
              />
            }
          />
          {canAnalyze && unsupported && (
            <p
              id="analysis-filter-limit"
              className="text-muted-foreground text-sm"
            >
              {t("Clear ID, duration and cost filters to analyze traces.")}
            </p>
          )}
          <MetricFilterSummary
            value={metricFilters}
            onChange={updateMetrics}
            onClear={clearFilters}
          />
        </>
      }
    >
      {canAnalyze && selection && (
        <AnalyzeDialog
          selection={selection}
          onClose={() => setSelection(undefined)}
          onCreated={(analysis) =>
            navigate(
              `${basePath}/findings?tab=history&analysis=${encodeURIComponent(analysis.id)}`,
            )
          }
        />
      )}
      {metadata === null ? (
        <Empty
          icon={<PulseIcon aria-hidden="true" />}
          title={t("Trace search paused")}
          description={t("Correct the metadata key to resume searching.")}
        />
      ) : (
        <TraceList
          query={list}
          page={page}
          workspaceId={workspace.id}
          sort={sort}
          onSortChange={setSort}
          onRefresh={() => setNow(Date.now())}
        />
      )}
    </Page>
  );
}
/** Session and run IDs carry their kind prefix; any other ID searches threads. */
function idFilters(value: string) {
  const id = value.trim();
  return {
    session_id: id.startsWith("sess_") ? id : "",
    thread_id: id && !/^(sess|run)_/.test(id) ? id : "",
    run_id: id.startsWith("run_") ? id : "",
  };
}

function MetadataFilter({
  rows,
  keyErrors,
  knownKeys,
  onChange,
}: {
  rows: MetadataRow[];
  keyErrors: (string | null)[];
  /** Optional scalar root-key suggestions from the current page. */
  knownKeys: readonly string[];
  onChange: (rows: MetadataRow[]) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const active = rows.filter(
    (row, index) =>
      !keyErrors[index] && row.key.trim() !== "" && row.value.trim() !== "",
  ).length;
  function update(id: string, patch: Partial<MetadataRow>) {
    onChange(rows.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  }
  return (
    <Popover
      open={open}
      onOpenChange={(value) => {
        if (value && rows.length === 0) onChange([metadataRow()]);
        setOpen(value);
      }}
    >
      <PopoverTrigger
        render={
          <Button
            variant="outline"
            type="button"
            className={styles.filterTrigger}
          />
        }
      >
        <span className={styles.chipLabel}>{t("Metadata")}</span>
        {active > 0 && <span className={styles.filterCount}>{active}</span>}
        <CaretDownIcon size={16} aria-hidden="true" />
      </PopoverTrigger>
      <PopoverPopup
        aria-label={t("Metadata")}
        align="start"
        className={`${styles.metadataPopup} ${filterStyles.popup}`}
      >
        <div className={styles.filterPopover}>
          <div className={styles.metadataRows}>
            {rows.map((row, index) => (
              <div key={row.id} className={styles.metadataRow}>
                <Combobox
                  items={knownKeys}
                  value={row.key || null}
                  inputValue={row.key}
                  onInputValueChange={(key) => update(row.id, { key })}
                  onValueChange={(key) => update(row.id, { key: key ?? "" })}
                  autoComplete="off"
                >
                  <ComboboxInput
                    aria-label={`${t("Metadata key")} ${index + 1}`}
                    aria-invalid={!!keyErrors[index] || undefined}
                    aria-describedby={
                      keyErrors[index]
                        ? `metadata-key-error-${row.id}`
                        : undefined
                    }
                    placeholder={t("Attribute")}
                  />
                  <ComboboxPopup>
                    <ComboboxEmpty>
                      {t("No matching suggestions")}
                    </ComboboxEmpty>
                    <ComboboxList>
                      {(key: string) => (
                        <ComboboxItem key={key} value={key}>
                          {key}
                        </ComboboxItem>
                      )}
                    </ComboboxList>
                  </ComboboxPopup>
                </Combobox>
                <Input
                  aria-label={`${t("Metadata value")} ${index + 1}`}
                  autoComplete="off"
                  placeholder={t("Value")}
                  value={row.value}
                  onChange={(event) =>
                    update(row.id, { value: event.target.value })
                  }
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={`${t("Remove filter")} ${index + 1}`}
                  title={t("Remove filter")}
                  onClick={() =>
                    onChange(rows.filter((item) => item.id !== row.id))
                  }
                >
                  <XIcon size={14} aria-hidden="true" />
                </Button>
                {keyErrors[index] && (
                  <p
                    className={styles.metadataError}
                    id={`metadata-key-error-${row.id}`}
                    role="alert"
                  >
                    {keyErrors[index]}
                  </p>
                )}
              </div>
            ))}
          </div>
          <div className={`${filterStyles.footer} ${styles.metadataFooter}`}>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className={styles.addFilter}
              disabled={rows.length >= 8}
              onClick={() => onChange([...rows, metadataRow()])}
            >
              <PlusIcon aria-hidden="true" />
              {t("Add filter")}
            </Button>
            <span>
              {t(
                "Enter or choose a root attribute name. Values match exactly.",
              )}
            </span>
          </div>
        </div>
      </PopoverPopup>
    </Popover>
  );
}

type TraceFilters = {
  from: string;
  to: string;
  session_id: string;
  thread_id: string;
  run_id: string;
  /** Exact `key:value` selectors; null while a key cannot be serialized. */
  metadata: string[] | null;
  agent_id: string;
  skill_available: string;
  skill_accessed: string;
  sort: ObservationSort;
  duration: NumericRange;
  cost: NumericRange;
  refresh: number;
};
/** One page of trace roots; the last page stays shown while the next loads. */
function useTraceList(
  filters: TraceFilters,
  cursor: string | undefined,
  metadataReady: boolean,
) {
  const client = useClient(),
    { workspace } = useWorkspace();
  const ranked =
    filters.sort.field !== "started" ||
    filters.sort.direction !== "desc" ||
    Boolean(
      filters.duration.min ||
      filters.duration.max ||
      filters.cost.min ||
      filters.cost.max,
    );
  const read = async ({ signal }: { signal: AbortSignal }) => {
    const common = {
      started_after: filters.from,
      started_before: filters.to,
      session_id: filters.session_id || undefined,
      thread_id: filters.thread_id || undefined,
      run_id: filters.run_id || undefined,
      attribute: filters.metadata?.length ? filters.metadata : undefined,
      agent_id: filters.agent_id || undefined,
      skill_available: filters.skill_available || undefined,
      skill_accessed: filters.skill_accessed || undefined,
      cursor,
      limit: 25,
    };
    if (ranked) {
      const result = data(
        await client.workspace(workspace.id).GET("/api/v1/traces/search", {
          params: {
            query: {
              ...common,
              order_by: filters.sort.field,
              direction: filters.sort.direction,
              min_duration_seconds: filters.duration.min || undefined,
              max_duration_seconds: filters.duration.max || undefined,
              min_cost_usd: filters.cost.min || undefined,
              max_cost_usd: filters.cost.max || undefined,
            },
          },
          signal,
        }),
      );
      return {
        items: result.items.map((item) => item.root),
        next_cursor: result.next_cursor,
        costs: Object.fromEntries(
          result.items.map((item) => [item.root.trace_id, item.cost_usd]),
        ),
      };
    }
    const result = data(
      await client.workspace(workspace.id).GET("/api/v1/traces", {
        params: { query: common },
        signal,
      }),
    );
    return { ...result, costs: undefined };
  };
  return useQuery({
    queryKey: ["trace-list", workspace.id, filters, cursor],
    queryFn: metadataReady ? read : skipToken,
    placeholderData: keepPreviousData,
    ...(ranked ? { staleTime: 0, gcTime: 0 } : {}),
    retry: false,
  });
}

function TraceList({
  query,
  page,
  workspaceId,
  sort,
  onSortChange,
  onRefresh,
}: {
  query: ReturnType<typeof useTraceList>;
  page: ReturnType<typeof useCursor>;
  workspaceId: string;
  sort: ObservationSort;
  onSortChange: (sort: ObservationSort) => void;
  onRefresh: () => void;
}) {
  const { basePath } = useWorkspace(),
    { t } = useTranslation();
  const costs = useListCosts(
    workspaceId,
    query.isSuccess && query.data.costs === undefined ? query.data.items : [],
  );
  if (query.isPending) return <Loading variant="table" columns={6} />;
  if (
    query.error instanceof ApiError &&
    query.error.status === 503 &&
    query.error.details.dependency !== "redis"
  )
    return (
      <Empty
        icon={<PulseIcon aria-hidden="true" />}
        title={t("Trace query unavailable")}
        description={t(
          "The trace backend is not configured or is temporarily unavailable. Run execution is independent of trace query.",
        )}
        action={
          <Button
            variant="outline"
            onClick={() => void query.refetch()}
            type="button"
          >
            {t("Try again")}
          </Button>
        }
      />
    );
  if (query.error || (query.data?.costs === undefined && costs.error))
    return (
      <ErrorNotice
        error={query.error ?? costs.error}
        retry={() => {
          if (
            query.error instanceof ApiError &&
            query.error.code === "invalid_cursor"
          ) {
            onRefresh();
            return;
          }
          void query.refetch();
          void costs.refetch();
        }}
      />
    );
  const items = query.data?.items ?? [];
  return (
    <div
      className={styles.results}
      aria-busy={query.isPlaceholderData || undefined}
    >
      {items.length ? (
        <TraceTable
          items={items}
          basePath={basePath}
          costs={
            query.data?.costs ?? (costs.isSuccess ? costs.data : undefined)
          }
          sort={sort}
          onSortChange={onSortChange}
        />
      ) : (
        <Empty
          icon={<PulseIcon aria-hidden="true" />}
          title={t("No traces in this range")}
          description={t(
            "Try a different range or fewer filters. Traces may be absent due to sampling, export, or retention.",
          )}
        />
      )}
      <CollectionFooter
        count={
          items.length
            ? t("{{count}} traces on this page", { count: items.length })
            : undefined
        }
      >
        <Pagination
          page={page}
          next={query.data?.next_cursor}
          pending={query.isPlaceholderData}
        />
      </CollectionFooter>
    </div>
  );
}
