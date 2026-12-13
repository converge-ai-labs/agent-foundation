import { Alert, AlertDescription, AlertTitle, Button } from "a13n-ui";
import {
  ArrowRightIcon,
  InfoIcon,
  MagnifyingGlassIcon,
} from "@phosphor-icons/react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { useClient } from "../../auth/context";
import { useWorkspace } from "../../layout/workspace";
import { ApiError } from "../../service-client";
import { data, type Schema } from "../../shared/api";
import {
  CollectionFooter,
  Empty,
  Pagination,
  ResourceTable,
  Toolbar,
  useCursor,
} from "../../shared/collection";
import {
  ErrorNotice,
  Loading,
  StatePill,
  Timestamp,
} from "../../shared/feedback";
import { TextAreaField } from "../../shared/forms";
import { CopyButton, Identifier } from "../../shared/identity";
import { Panel } from "../../shared/page";
import { RefreshButton } from "../../shared/time-range";
import { ScopeSessionLink } from "./session-scope";
import {
  isActive,
  rules,
  runPath,
  runStatusLabels,
  triggerLabels,
  useAnalyses,
  useScopeName,
} from "./shared";
import styles from "./findings.module.css";

/** The `analysis` search parameter names the analysis open in the inspector. */
export function useSelectedAnalysis() {
  const [search, setSearch] = useSearchParams();
  return {
    selectedId: search.get("analysis"),
    select: (id: string | null) =>
      setSearch((current) => {
        const next = new URLSearchParams(current);
        if (id) {
          next.set("tab", "history");
          next.set("analysis", id);
        } else next.delete("analysis");
        return next;
      }),
  };
}

function AnalysisStatus({ analysis }: { analysis: Schema["Analysis"] }) {
  const { t } = useTranslation();
  return (
    <StatePill
      state={analysis.run_status}
      label={t(runStatusLabels[analysis.run_status] ?? analysis.run_status)}
    />
  );
}

/** What was requested, without counts: a trace, a window, or every session trace. */
function RequestSummary({ analysis }: { analysis: Schema["Analysis"] }) {
  const { t } = useTranslation();
  const { scope } = analysis;
  const after = analysis.focus_after ?? scope.started_after;
  const before = analysis.focus_before ?? scope.started_before;
  return (
    <span className={styles.hint}>
      {scope.trace_id ? (
        t("Single trace")
      ) : after && before ? (
        <>
          <Timestamp value={after} /> – <Timestamp value={before} />
        </>
      ) : (
        t("All available traces")
      )}
      {" · "}
      {t(triggerLabels[analysis.trigger])}
    </span>
  );
}

/** Active analyses stay visible above the findings they are still producing. */
export function ActiveAnalyses() {
  const { t } = useTranslation(),
    { basePath } = useWorkspace(),
    { scopeName } = useScopeName(),
    { select } = useSelectedAnalysis(),
    query = useAnalyses(undefined);
  const active = query.data?.items.filter(isActive) ?? [];
  if (!active.length) return null;
  const [first] = active;
  return (
    <div className={styles.activity} role="status">
      <span className={styles.pulse} aria-hidden="true" />
      <div className={styles.activityText}>
        <strong>
          {active.length === 1
            ? t("Analysis in progress")
            : t("{{count}} analyses in progress", { count: active.length })}
        </strong>
        <span>
          {active.length === 1 ? (
            <>
              {scopeName(first)} ·{" "}
              <Timestamp value={first.created_at} relative />
            </>
          ) : (
            t("New findings appear here as they are published.")
          )}
        </span>
      </div>
      <div className={styles.activityActions}>
        {active.length === 1 && (
          <Button
            variant="ghost"
            size="sm"
            render={<Link to={runPath(basePath, first)} />}
          >
            {t("Open run")}
          </Button>
        )}
        {active.length === 1 ? (
          <Button variant="outline" size="sm" onClick={() => select(first.id)}>
            {t("View progress")}
            <ArrowRightIcon aria-hidden="true" />
          </Button>
        ) : (
          <Button
            variant="outline"
            size="sm"
            render={<Link to={`${basePath}/findings?tab=history`} />}
          >
            {t("Analysis history")}
            <ArrowRightIcon aria-hidden="true" />
          </Button>
        )}
      </div>
    </div>
  );
}

export function AnalysisHistory({ onStart }: { onStart?: () => void }) {
  const { t } = useTranslation(),
    page = useCursor(),
    { scopeName } = useScopeName(),
    { selectedId, select } = useSelectedAnalysis(),
    query = useAnalyses(page.cursor);

  return (
    <>
      <Toolbar
        trailing={
          <RefreshButton
            pending={query.isFetching}
            onRefresh={() => void query.refetch()}
          />
        }
      />
      <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      {query.isPending ? (
        <Loading variant="table" columns={4} />
      ) : (
        query.isSuccess &&
        (query.data.items.length ? (
          <ResourceTable
            className={styles.historyTable}
            items={query.data.items}
            caption={t("Analysis history")}
            onRowActivate={(item) => select(item.id)}
            columns={[
              {
                label: t("Scope"),
                dataColumn: "scope",
                tone: "primary",
                render: (item) => (
                  <>
                    <button
                      type="button"
                      title={scopeName(item)}
                      className={styles.rowTitle}
                      aria-current={item.id === selectedId || undefined}
                      onClick={() => select(item.id)}
                    >
                      {scopeName(item)}
                    </button>
                    <RequestSummary analysis={item} />
                  </>
                ),
              },
              {
                label: t("Status"),
                dataColumn: "status",
                render: (item) => <AnalysisStatus analysis={item} />,
              },
              {
                label: t("Results"),
                dataColumn: "results",
                render: (item) => {
                  if (isActive(item)) return "—";
                  const counts = [
                    item.finding_count &&
                      t("{{count}} findings", { count: item.finding_count }),
                    item.recurrence_count &&
                      t("{{count}} recurrences", {
                        count: item.recurrence_count,
                      }),
                  ].filter(Boolean);
                  return counts.length
                    ? counts.join(" · ")
                    : item.run_status === "completed"
                      ? t("No findings")
                      : "—";
                },
              },
              {
                label: t("Created"),
                dataColumn: "created",
                render: (item) => (
                  <Timestamp value={item.created_at} relative />
                ),
              },
            ]}
          />
        ) : (
          <Empty
            icon={<MagnifyingGlassIcon aria-hidden="true" />}
            title={t("No analyses yet")}
            description={t(
              "Analyze traces to find potential issues in agent runs.",
            )}
            action={
              onStart && (
                <Button onClick={onStart}>{t("Analyze traces")}</Button>
              )
            }
          />
        ))
      )}
      <CollectionFooter>
        <Pagination page={page} next={query.data?.next_cursor} />
      </CollectionFooter>
      {selectedId && (
        <SelectedAnalysis id={selectedId} onClose={() => select(null)} />
      )}
    </>
  );
}

/** Resolve a deep link independently of the history table's current page. */
function SelectedAnalysis({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace } = useWorkspace();
  const query = useQuery({
    queryKey: ["finding-analysis", workspace.id, id],
    queryFn: ({ signal }) =>
      client
        .workspace(workspace.id)
        .GET("/api/v1/finding-analyses/{analysis_id}", {
          params: { path: { analysis_id: id } },
          signal,
        })
        .then(data)
        .catch((error: unknown) => {
          if (error instanceof ApiError && error.status === 404) return null;
          throw error;
        }),
    refetchInterval: (query) =>
      query.state.data && isActive(query.state.data) ? 3000 : false,
  });
  const analysis = query.data;
  return analysis ? (
    <AnalysisInspector analysis={analysis} onClose={onClose} />
  ) : (
    <Panel
      open
      defaultWidth={520}
      dismissOnOutsidePress
      title={t("Analysis details")}
      onClose={onClose}
    >
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorNotice error={query.error} retry={() => void query.refetch()} />
      ) : (
        <p>{t("Analysis not found")}</p>
      )}
    </Panel>
  );
}

/**
 * Inspects one analysis beside the history it belongs to.
 */
function AnalysisInspector({
  analysis,
  onClose,
}: {
  analysis: Schema["Analysis"];
  onClose: () => void;
}) {
  const { t } = useTranslation(),
    { basePath } = useWorkspace(),
    { scopeName } = useScopeName();
  const { scope } = analysis;
  const after = analysis.focus_after ?? scope.started_after;
  const before = analysis.focus_before ?? scope.started_before;
  const active = isActive(analysis);
  const readIds = new Set(analysis.read_trace_ids);
  const traces = [
    ...new Set([...(scope.trace_id ? [scope.trace_id] : []), ...readIds]),
  ];
  const presets = new Set(analysis.presets);
  return (
    <Panel
      open
      label={t("Analysis details")}
      defaultWidth={520}
      dismissOnOutsidePress
      onClose={onClose}
      title={<strong>{scopeName(analysis)}</strong>}
    >
      <div className={styles.inspector}>
        <dl className={styles.overview}>
          <div>
            <dt>{t("Status")}</dt>
            <dd>
              <AnalysisStatus analysis={analysis} />
            </dd>
          </div>
          <div>
            <dt>{t("Trigger")}</dt>
            <dd>{t(triggerLabels[analysis.trigger])}</dd>
          </div>
          <div>
            <dt>{t("Created")}</dt>
            <dd>
              <Timestamp value={analysis.created_at} />
            </dd>
          </div>
          <div>
            <dt>{t("Scope")}</dt>
            <dd>
              {analysis.agent_id && !scope.session_ids?.length ? (
                <Link
                  className={styles.link}
                  to={`${basePath}/agents/${analysis.agent_id}`}
                >
                  {scopeName(analysis)}
                </Link>
              ) : (
                scopeName(analysis)
              )}
            </dd>
          </div>
          <div>
            <dt>{t("Focus window")}</dt>
            <dd>
              {scope.trace_id ? (
                t("Single trace")
              ) : after && before ? (
                <span>
                  <Timestamp value={after} /> – <Timestamp value={before} />
                </span>
              ) : (
                t("All available traces")
              )}
            </dd>
          </div>
          {!!scope.attribute?.length && (
            <div>
              <dt>{t("Attributes")}</dt>
              <dd>
                {scope.attribute.map((selector) => (
                  <div key={selector}>
                    <code>{selector}</code>
                  </div>
                ))}
              </dd>
            </div>
          )}
          {scope.skill_available != null && (
            <div>
              <dt>{t("Available Skill")}</dt>
              <dd>
                <code>{scope.skill_available}</code>
              </dd>
            </div>
          )}
          {scope.skill_accessed != null && (
            <div>
              <dt>{t("Accessed Skill")}</dt>
              <dd>
                <code>{scope.skill_accessed}</code>
              </dd>
            </div>
          )}
          {analysis.previous_analysis_id && (
            <div>
              <dt>{t("Comparison")}</dt>
              <dd>
                <Link
                  className={styles.link}
                  to={`${basePath}/findings?tab=history&analysis=${encodeURIComponent(analysis.previous_analysis_id)}`}
                >
                  {t("Previous analysis")}
                </Link>
              </dd>
            </div>
          )}
          <div>
            <dt>{t("Checks")}</dt>
            <dd className={styles.checkList}>
              {rules
                .filter((rule) => presets.has(rule.key))
                .map((rule) => (
                  <span key={rule.key}>{t(rule.label)}</span>
                ))}
            </dd>
          </div>
        </dl>
        <Button
          className={styles.inspectorAction}
          render={<Link to={runPath(basePath, analysis)} />}
        >
          {t("Open analysis run")}
          <ArrowRightIcon aria-hidden="true" />
        </Button>
        {active ? (
          <Alert variant="info">
            <InfoIcon aria-hidden="true" />
            <AlertTitle>{t("Analysis in progress")}</AlertTitle>
            <AlertDescription>
              <p>
                {t(
                  "Counts update as the analyst reads traces and publishes findings.",
                )}
              </p>
            </AlertDescription>
          </Alert>
        ) : (
          ["failed", "cancelled"].includes(analysis.run_status) && (
            <Alert>
              <InfoIcon aria-hidden="true" />
              <AlertTitle>{t("Analysis ended early")}</AlertTitle>
              <AlertDescription>
                <p>
                  {t(
                    "Published findings remain available. The analysis run explains what happened.",
                  )}
                </p>
              </AlertDescription>
            </Alert>
          )
        )}
        <section
          className={styles.inspectorSection}
          aria-labelledby={`${analysis.id}-evidence`}
        >
          <h3 id={`${analysis.id}-evidence`}>{t("Evidence")}</h3>
          <dl className={styles.figures}>
            <div>
              <dt>{t("trace.read")}</dt>
              <dd>{analysis.read_trace_ids.length}</dd>
              <p>{t("Traces opened successfully")}</p>
            </div>
            <div>
              <dt>{t("Cited")}</dt>
              <dd>{analysis.cited_trace_count}</dd>
              <p>{t("Traces cited as evidence")}</p>
            </div>
            <div>
              <dt>{t("New findings")}</dt>
              <dd>{analysis.finding_count}</dd>
              <p>{active ? t("Published so far") : t("Published")}</p>
            </div>
            <div>
              <dt>{t("Recurrences")}</dt>
              <dd>{analysis.recurrence_count}</dd>
              <p>{active ? t("Published so far") : t("Published")}</p>
            </div>
          </dl>
          <p className={styles.hint}>
            {t(
              "Counts do not indicate full coverage. Open the analysis run for the full report.",
            )}
          </p>
        </section>
        {traces.length > 0 && (
          <section
            className={styles.inspectorSection}
            aria-labelledby={`${analysis.id}-traces`}
          >
            <h3 id={`${analysis.id}-traces`}>{t("Traces")}</h3>
            <ul className={styles.traceList}>
              {traces.map((trace) => (
                <li key={trace}>
                  <span className={styles.traceId}>
                    <Link to={`${basePath}/traces/${trace}`}>
                      <Identifier value={trace} />
                    </Link>
                    <CopyButton
                      value={trace}
                      iconOnly
                      copyLabel={t("Copy trace ID")}
                    />
                  </span>
                  <span
                    className={styles.traceRead}
                    data-read={readIds.has(trace) || undefined}
                  >
                    {readIds.has(trace)
                      ? t("trace.read")
                      : active
                        ? t("Not read yet")
                        : t("Not read")}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
        {!!scope.session_ids?.length && (
          <section
            className={styles.inspectorSection}
            aria-labelledby={`${analysis.id}-sessions`}
          >
            <h3 id={`${analysis.id}-sessions`}>{t("Requested sessions")}</h3>
            <ul className={styles.scopeSessions}>
              {scope.session_ids.map((id) => (
                <ScopeSessionLink key={id} id={id} />
              ))}
            </ul>
          </section>
        )}
        {analysis.instructions && (
          <TextAreaField
            readOnly
            label={t("Requirements for this analysis")}
            value={analysis.instructions}
            onChange={() => {}}
          />
        )}
      </div>
    </Panel>
  );
}
