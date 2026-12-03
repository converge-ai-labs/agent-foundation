import {
  ArrowRight,
  ArrowUp,
  CaretDown,
  CaretLeft,
  CaretRight,
  CaretUp,
  Check,
} from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useId, useState } from "react";
import { useTranslation } from "../i18n";
import { errorMessage } from "../i18n/error-message";
import { ApiError, result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import styles from "./conversation.module.css";
import { QuestionInput, type QuestionDraft } from "./question-input";

function isAnswered(value: string | string[] | undefined): boolean {
  return typeof value === "string" ? !!value.trim() : !!value?.length;
}

export function AsyncQuestions({ threadId }: { threadId: string }) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const key = [
    "thread",
    threadId,
    "tool-executions",
    "open-questions",
  ] as const;
  const open = useQuery({
    queryKey: key,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/tool-executions", {
          params: {
            path: { thread_id: threadId },
            query: { kind: "external", active: true },
          },
          signal,
        }),
      ),
  });
  const [selected, select] = useState<string>();
  const [steps, setSteps] = useState<Record<string, number>>({});
  const [collapsed, collapse] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, QuestionDraft>>({});
  const bodyId = useId();
  const requests = (open.data ?? []).flatMap((item) =>
    item.status === "running" &&
    item.external?.kind === "ask_user_question" &&
    item.external.awaiting_response
      ? [
          {
            id: item.execution_id,
            questions: item.external.arguments.questions,
          },
        ]
      : [],
  );
  const index = Math.max(
    0,
    requests.findIndex((request) => request.id === selected),
  );
  const current = requests[index];
  const draft = current ? (drafts[current.id] ?? {}) : {};
  const questionCount = current?.questions.length ?? 0;
  const rawStep = current ? (steps[current.id] ?? 0) : 0;
  const step = Math.min(rawStep, Math.max(0, questionCount - 1));
  const activeQuestion = current?.questions[step];
  const answeredCount = current
    ? current.questions.filter((item) => isAnswered(draft[item.question]))
        .length
    : 0;
  const complete = current ? answeredCount === current.questions.length : false;
  const currentAnswered = activeQuestion
    ? isAnswered(draft[activeQuestion.question])
    : false;
  const nextUnanswered =
    current && !complete
      ? current.questions.findIndex(
          (item, i) => i > step && !isAnswered(draft[item.question]),
        )
      : -1;
  const fallbackUnanswered =
    current && !complete && nextUnanswered === -1
      ? current.questions.findIndex((item) => !isAnswered(draft[item.question]))
      : nextUnanswered;
  const showNextStep =
    questionCount > 1 &&
    !complete &&
    currentAnswered &&
    fallbackUnanswered !== -1;

  // Disambiguate request pill labels when two open requests share a header.
  const headerTotals = new Map<string, number>();
  for (const request of requests) {
    const label = request.questions[0]?.header || t("Question");
    headerTotals.set(label, (headerTotals.get(label) ?? 0) + 1);
  }
  const headerSeen = new Map<string, number>();
  const requestLabels = requests.map((request) => {
    const base = request.questions[0]?.header || t("Question");
    const total = headerTotals.get(base) ?? 1;
    if (total === 1) return base;
    const count = (headerSeen.get(base) ?? 0) + 1;
    headerSeen.set(base, count);
    return `${base} ${count}`;
  });

  const settle = useMutation({
    mutationFn: ({ id, answers }: { id: string; answers?: QuestionDraft }) => {
      const params = { path: { thread_id: threadId, execution_id: id } };
      return answers
        ? result(
            client.POST(
              "/api/threads/{thread_id}/tool-executions/{execution_id}/respond",
              {
                params,
                body: { status: "succeeded", value: { answers } },
              },
            ),
          )
        : result(
            client.POST(
              "/api/threads/{thread_id}/tool-executions/{execution_id}/cancel",
              { params },
            ),
          );
    },
    onSuccess: (_, { id }) => {
      queries.setQueryData<Schema<"ToolExecutionView">[]>(key, (items) =>
        items?.filter((item) => item.execution_id !== id),
      );
      setDrafts(({ [id]: _answer, ...remaining }) => remaining);
      setSteps(({ [id]: _step, ...remaining }) => remaining);
      void queries.invalidateQueries({
        queryKey: ["thread", threadId, "tool-executions"],
      });
    },
  });
  const selectRequest = (id: string | undefined) => {
    settle.reset();
    select(id);
  };
  const page = (next: number) => selectRequest(requests[next]?.id);
  const busy = settle.isPending;
  const toggle = collapsed ? t("Expand questions") : t("Minimize questions");
  const preview = activeQuestion?.question ?? current?.questions[0]?.question;
  const conflict =
    settle.error instanceof ApiError && settle.error.status === 409;
  const failure = settle.error && (
    <div className={styles.asyncQuestionError}>
      <span role="alert">
        {conflict
          ? t("This question changed. Refresh to see its current state.")
          : errorMessage(settle.error, t)}
      </span>
      {conflict && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => {
            settle.reset();
            void open.refetch();
          }}
        >
          {t("Refresh")}
        </Button>
      )}
    </div>
  );
  const showRequestPills = requests.length > 1 && requests.length <= 3;
  const submitOrAdvance = () => {
    if (!current || busy) return;
    if (complete) {
      settle.mutate({ id: current.id, answers: draft });
    } else if (showNextStep) {
      setSteps((previous) => ({
        ...previous,
        [current.id]: fallbackUnanswered,
      }));
    }
  };
  return (
    <>
      <span className="sr-only" aria-live="polite">
        {current
          ? t("Open questions: {{total}}", { total: requests.length })
          : ""}
      </span>
      {current && activeQuestion && (
        <section
          className={styles.asyncQuestions}
          aria-label={t("Open questions")}
        >
          <div
            className={styles.asyncQuestionHeader}
            data-collapsed={collapsed || undefined}
          >
            <Button
              type="button"
              variant="ghost"
              className={styles.asyncQuestionTitle}
              aria-label={toggle}
              aria-expanded={!collapsed}
              aria-controls={bodyId}
              onClick={() => collapse(!collapsed)}
            >
              {collapsed ? <CaretUp size={12} /> : <CaretDown size={12} />}
              <span className={styles.asyncQuestionHeading}>
                {requests.length > 1 || questionCount > 1
                  ? t("Questions")
                  : t("Question")}
              </span>
              {collapsed && (
                <>
                  {requests.length > 1 && (
                    <span
                      className={styles.asyncQuestionCount}
                      aria-hidden="true"
                    >
                      {requests.length}
                    </span>
                  )}
                  {preview && (
                    <>
                      <span
                        className={styles.asyncQuestionDivider}
                        aria-hidden="true"
                      >
                        ·
                      </span>
                      <span className={styles.asyncQuestionPreview}>
                        {preview}
                      </span>
                    </>
                  )}
                </>
              )}
            </Button>
            {showRequestPills && (
              <div
                className={styles.asyncRequestPills}
                role="tablist"
                aria-label={t("Open questions")}
              >
                {requests.map((request, i) => {
                  const reqDraft = drafts[request.id] ?? {};
                  const reqReady = request.questions.every((item) =>
                    isAnswered(reqDraft[item.question]),
                  );
                  return (
                    <button
                      key={request.id}
                      type="button"
                      role="tab"
                      aria-selected={i === index}
                      disabled={busy}
                      className={styles.asyncRequestPill}
                      onClick={() => selectRequest(request.id)}
                    >
                      {reqReady && (
                        <Check size={11} weight="bold" aria-hidden="true" />
                      )}
                      <span>{requestLabels[i]}</span>
                    </button>
                  );
                })}
              </div>
            )}
            {requests.length > 1 && (
              <div
                className={styles.asyncQuestionPagerGroup}
                data-pills-visible={showRequestPills || undefined}
              >
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("Previous question")}
                  disabled={busy || index === 0}
                  onClick={() => page(index - 1)}
                >
                  <CaretLeft size={14} />
                </Button>
                <span className={styles.asyncQuestionPager}>
                  {index + 1} / {requests.length}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("Next question")}
                  disabled={busy || index === requests.length - 1}
                  onClick={() => page(index + 1)}
                >
                  <CaretRight size={14} />
                </Button>
              </div>
            )}
          </div>
          <div id={bodyId} hidden={collapsed}>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                submitOrAdvance();
              }}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                  event.preventDefault();
                  submitOrAdvance();
                }
              }}
            >
              {questionCount > 1 && (
                <div
                  className={styles.asyncQuestionSteps}
                  role="tablist"
                  aria-label={t("Questions")}
                >
                  {current.questions.map((item, i) => {
                    const done = isAnswered(draft[item.question]);
                    return (
                      <button
                        key={item.question}
                        type="button"
                        role="tab"
                        aria-selected={i === step}
                        data-answered={done || undefined}
                        className={styles.asyncQuestionStep}
                        onClick={() =>
                          setSteps((previous) => ({
                            ...previous,
                            [current.id]: i,
                          }))
                        }
                      >
                        {done ? (
                          <Check size={12} weight="bold" aria-hidden="true" />
                        ) : (
                          <span
                            className={styles.asyncQuestionStepIndex}
                            aria-hidden="true"
                          >
                            {i + 1}
                          </span>
                        )}
                        <span>{item.header}</span>
                      </button>
                    );
                  })}
                </div>
              )}
              <div className={styles.asyncQuestionBody}>
                <QuestionInput
                  key={`${current.id}:${step}`}
                  compact
                  hideHeader={questionCount > 1}
                  request={{
                    request_id: current.id,
                    questions: [
                      {
                        header: activeQuestion.header,
                        question: activeQuestion.question,
                        options: activeQuestion.options,
                        multi_select: activeQuestion.multiSelect,
                      },
                    ],
                  }}
                  draft={draft}
                  onDraftChange={(next) =>
                    setDrafts((previous) => ({
                      ...previous,
                      [current.id]: next,
                    }))
                  }
                />
              </div>
              <div className={styles.asyncQuestionFooter}>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className={styles.asyncQuestionDismiss}
                  disabled={busy}
                  onClick={() => settle.mutate({ id: current.id })}
                >
                  {t("Dismiss")}
                </Button>
                {failure}
                {questionCount > 1 && !failure && (
                  <span className={styles.asyncQuestionProgress}>
                    {answeredCount} / {questionCount}
                  </span>
                )}
                {showNextStep ? (
                  <Button
                    type="button"
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      setSteps((previous) => ({
                        ...previous,
                        [current.id]: fallbackUnanswered,
                      }))
                    }
                  >
                    <span>{t("Next", { context: "question" })}</span>
                    <ArrowRight size={14} weight="bold" aria-hidden="true" />
                  </Button>
                ) : (
                  <Button
                    type="submit"
                    size="sm"
                    disabled={!complete || busy}
                    aria-busy={busy}
                  >
                    <ArrowUp size={14} weight="bold" aria-hidden="true" />
                    <span>
                      {busy && settle.variables?.answers
                        ? t("Sending…")
                        : t("Send")}
                    </span>
                  </Button>
                )}
              </div>
            </form>
          </div>
          {collapsed && failure && (
            <div className={styles.asyncQuestionFooter}>{failure}</div>
          )}
        </section>
      )}
    </>
  );
}
