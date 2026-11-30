import { AguiContent, Button, DisclosureSection } from "a13n-ui";
import { useState } from "react";
import { Link } from "react-router";
import { useTranslation } from "react-i18next";
import type { Schema } from "../../../../shared/api";
import { ContextWindow } from "../../context-window";
import { useRequestMetrics } from "../../queries";
import { ErrorNotice } from "../../../../shared/feedback";
import { formatCost } from "../../../../shared/cost";
import { Patch } from "../../../../shared/diff";
import {
  formatDuration,
  formatSpeed,
  formatTokens,
  resultExcerpt,
  tokenFigures,
} from "../../format";
import type {
  ActionEntry,
  ContentEntry,
  ModelEntry,
  OtherEntry,
  TimelineEntry,
} from "../../timeline";
import { MessageAuthor } from "../../message-author";
import { readQuestions } from "../questions";
import { entryWait, waitingLabel, workState } from "../entry-language";
import { PaneSection, PaneStats, PaneValue, RawDialog } from "./pane-parts";
import type { RunScope } from "./scope";
import {
  StoredContent,
  ItemContents,
  LegacyTruncation,
} from "../../stored-content";
import styles from "./pane.module.css";

/** What one row holds, opened in place under it. */
export function EntryPane({
  entry,
  scope,
}: {
  entry: TimelineEntry;
  scope: RunScope;
}) {
  if (entry.kind === "model")
    return <ModelPane entry={entry} runId={scope.run.id} />;
  if (
    entry.kind === "reasoning" ||
    entry.kind === "user_input" ||
    entry.kind === "guidance" ||
    entry.kind === "hidden" ||
    entry.kind === "reply"
  )
    return <ContentPane entry={entry} />;
  if (entry.kind === "other") return <OtherPane entry={entry} />;
  if (!isAction(entry)) return null;
  return <ActionPane entry={entry} scope={scope} />;
}

/** Every entry that specializes a call carries the call's own arguments. */
function isAction(entry: TimelineEntry): entry is ActionEntry {
  return "arguments" in entry;
}

function ModelPane({ entry, runId }: { entry: ModelEntry; runId: string }) {
  const { t } = useTranslation();
  const usage = entry.usage;
  const metrics = useRequestMetrics(runId, usage?.recordId);
  const reasoning = entry.children.filter(
    (child): child is ContentEntry => child.kind === "reasoning",
  );
  const calls = entry.children.filter(isAction);
  const replies = entry.children.filter(
    (child): child is ContentEntry => child.kind === "reply",
  );
  return (
    <div className={styles.pane}>
      <PaneStats
        facts={[
          // Tokens nobody reported are unknown: the fact is absent, not zero.
          usage &&
            entry.reportedUsage &&
            t("{{tokens}} in", { tokens: formatTokens(usage.inputTokens) }),
          usage &&
            entry.reportedUsage &&
            t("{{tokens}} out", { tokens: formatTokens(usage.outputTokens) }),
          usage &&
            tokenFigures(t, {
              input: usage.inputTokens,
              output: usage.outputTokens,
              cached: usage.cacheReadTokens,
            }).cache,
          usage?.costUsd ? formatCost(usage.costUsd) : null,
          entry.durationMs !== null ? formatDuration(entry.durationMs) : null,
          metrics.data?.time_to_first_chunk_seconds != null &&
            t("{{duration}} to first token", {
              duration: formatDuration(
                metrics.data.time_to_first_chunk_seconds * 1000,
              ),
            }),
          metrics.data?.output_tokens_per_second != null
            ? formatSpeed(t, metrics.data.output_tokens_per_second)
            : null,
          entry.contextTokens
            ? t("{{tokens}} context", {
                tokens: formatTokens(entry.contextTokens),
              })
            : null,
          entry.stopReason &&
            t("stop {{reason}}", { reason: entry.stopReason }),
          entry.errorCode,
          entry.errorStatus !== null &&
            t("HTTP {{status}}", { status: entry.errorStatus }),
        ]}
        action={<RawDialog title={t("Model request")} value={entry} />}
      />
      <ErrorNotice error={metrics.error} retry={() => void metrics.refetch()} />
      {entry.errorDetail && (
        <PaneSection label={t("Error")}>
          <pre className={styles.paneCode}>{entry.errorDetail}</pre>
        </PaneSection>
      )}
      {usage?.recordId && (
        <ContextWindow scope={{ record_id: usage.recordId }} />
      )}
      <PaneSection label={t("Response", { context: "model" })}>
        {reasoning.length || calls.length || replies.length ? (
          <div className={styles.responseBody}>
            {reasoning.map((child) => (
              <p key={child.id} className={styles.responseText}>
                {resultExcerpt(child.text, 400)}
              </p>
            ))}
            {calls.map((call) => (
              <p key={call.id} className={styles.responseCall}>
                <code>{call.name ?? t("Tool call")}</code>
                <span>{resultExcerpt(call.arguments, 160)}</span>
              </p>
            ))}
            {replies.map((child) => (
              <p key={child.id} className={styles.responseText}>
                {resultExcerpt(child.text, 320)}
              </p>
            ))}
          </div>
        ) : (
          <p className={styles.paneNote}>
            {t("This request produced no retained output.")}
          </p>
        )}
      </PaneSection>
      <DisclosureSection
        className={styles.paneDisclosure}
        title={
          <>
            {entry.messageCount === null
              ? t("Request")
              : t("Request · {{count}} messages", {
                  count: entry.messageCount,
                })}
          </>
        }
      >
        <p className={styles.paneNote}>
          {t(
            "The service retains observed execution, not the full prompt sent to the provider.",
          )}
        </p>
      </DisclosureSection>
    </div>
  );
}

function ActionPane({ entry, scope }: { entry: ActionEntry; scope: RunScope }) {
  const { t } = useTranslation();
  const questions = entry.hitl
    ? readQuestions(entry.arguments as Schema["JsonValue"])
    : null;
  return (
    <div className={styles.pane}>
      <PaneStats
        facts={[
          entry.durationMs !== null ? formatDuration(entry.durationMs) : null,
          entry.outcome ??
            (entry.waitingReason
              ? waitingLabel(entryWait(entry), t)
              : t(`state.${entry.state}`, { defaultValue: entry.state })),
          entry.callCount !== null
            ? t("{{count}} inner calls", { count: entry.callCount })
            : null,
          entry.providerUsage?.costUsd
            ? formatCost(entry.providerUsage.costUsd)
            : null,
        ]}
        action={<RawDialog title={entry.name ?? t("Entry")} value={entry} />}
      />
      {entry.dispatchOnly && (
        <p className={styles.paneNote}>
          {t(
            "This row describes the dispatch. The child thread reports its own result.",
          )}
        </p>
      )}
      {scope.child && entry.kind === "subagent" && (
        <p className={styles.paneLinks}>
          <Link to={scope.child.path}>
            {t("Open {{name}} in full", { name: entry.name ?? t("subagent") })}
          </Link>
        </p>
      )}
      {entry.hitl && (
        <PaneSection
          label={t(entry.hitl === "question" ? "Question" : "Approval")}
        >
          {questions ? (
            <div className={styles.questionSummary}>
              {questions.map((question, index) => (
                <div key={index}>
                  <strong>{question.header}</strong>
                  <p>{question.question}</p>
                  <p className={styles.paneNote}>
                    {question.options.map((option) => option.label).join(" · ")}
                  </p>
                </div>
              ))}
            </div>
          ) : (
            <PaneValue value={entry.arguments} />
          )}
          {workState(entry.state, scope.run.status) === "waiting" ? (
            scope.answerable ? (
              <Button
                size="sm"
                variant="outline"
                type="button"
                onClick={scope.jumpToDock}
              >
                {t("Answer below")}
              </Button>
            ) : (
              <p className={styles.paneNote}>
                {t("The owning application answers this request.")}
              </p>
            )
          ) : (
            <p className={styles.paneNote}>
              {resultExcerpt(entry.result, 200) || t("Resolved.")}
            </p>
          )}
        </PaneSection>
      )}
      {!entry.hitl && (
        <div className={styles.paneColumns}>
          <PaneSection label={t("Arguments")}>
            <StoredContent
              itemId={entry.itemId ?? entry.id}
              field="arguments"
              value={entry.arguments}
              renderValue={(value) => <PaneValue value={value} />}
            />
          </PaneSection>
          <PaneSection label={t("Result")}>
            {entry.resultParts ? (
              <AguiContent parts={entry.resultParts} />
            ) : (
              <StoredContent
                itemId={entry.itemId ?? entry.id}
                field="result"
                value={entry.result}
                renderValue={(value) => <PaneValue value={value} />}
              />
            )}
          </PaneSection>
        </div>
      )}
      {entry.edit && (
        <PaneSection
          label={t("Patch")}
          action={
            <code className={styles.panePath}>{entry.edit.filePath}</code>
          }
        >
          <Patch hunks={entry.edit.diff.hunks} />
        </PaneSection>
      )}
      {entry.failure != null && (
        <PaneSection label={t("Error details")}>
          <PaneValue value={entry.failure} />
        </PaneSection>
      )}
      <ItemContents
        itemId={entry.itemId ?? entry.id}
        exclude={entry.hitl ? [] : ["arguments", "result"]}
      />
    </div>
  );
}

function ContentPane({ entry }: { entry: ContentEntry }) {
  const { t } = useTranslation();
  return (
    <div className={styles.pane}>
      {/* Guidance is someone's message; its author is part of the record. */}
      {entry.kind === "guidance" && !entry.steeringSource && (
        <MessageAuthor entryId={entry.sourceId} plain />
      )}
      {entry.kind === "hidden" && (
        <p className={styles.paneNote}>
          {t("The model read this input. Chat does not show it.")}
        </p>
      )}
      <div className={styles.reasoningProse}>
        {entry.text ? (
          <StoredContent
            itemId={entry.id}
            field="text"
            value={entry.text}
            // Producers tag hidden input for the model; Markdown would drop it.
            renderValue={
              entry.kind === "hidden"
                ? (value) => (
                    <pre className={styles.paneCode}>{String(value)}</pre>
                  )
                : undefined
            }
          />
        ) : (
          <p className={styles.paneNote}>{t("No text was retained.")}</p>
        )}
      </div>
      {entry.protectedReasoning && (
        <p className={styles.paneNote}>
          {t("The provider retained protected reasoning content.")}
        </p>
      )}
      <LegacyTruncation itemId={entry.id} />
    </div>
  );
}

const observationsPerPage = 20;

function OtherPane({ entry }: { entry: OtherEntry }) {
  const { t, i18n } = useTranslation();
  const [visibleCount, setVisibleCount] = useState(observationsPerPage);
  return (
    <div className={styles.pane}>
      <ul className={styles.observations}>
        {entry.observations.slice(0, visibleCount).map((observation) => (
          <li key={observation.id}>
            <code>{observation.name}</code>
            <span>
              {observation.occurredAt &&
                new Intl.DateTimeFormat(i18n.resolvedLanguage, {
                  timeStyle: "medium",
                }).format(new Date(observation.occurredAt))}
            </span>
            <RawDialog
              title={observation.name}
              value={observation.detail}
              label={t("Raw", { context: "json" })}
            />
            <ItemContents
              itemId={observation.id}
              className={styles.observationContents}
            />
          </li>
        ))}
      </ul>
      {visibleCount < entry.observations.length && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() =>
            setVisibleCount((count) => count + observationsPerPage)
          }
        >
          {t("Load more")}
        </Button>
      )}
    </div>
  );
}
