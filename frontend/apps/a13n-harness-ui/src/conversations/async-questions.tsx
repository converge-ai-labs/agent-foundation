import {
  CaretDown,
  CaretLeft,
  CaretRight,
  CaretUp,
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
  const [collapsed, collapse] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, QuestionDraft>>({});
  const bodyId = useId();
  const questions = (open.data ?? []).flatMap((item) =>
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
    questions.findIndex((question) => question.id === selected),
  );
  const current = questions[index];
  const draft = current ? (drafts[current.id] ?? {}) : {};
  const complete = current?.questions.every((question) => {
    const answer = draft[question.question];
    return typeof answer === "string" ? !!answer.trim() : !!answer?.length;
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
      void queries.invalidateQueries({
        queryKey: ["thread", threadId, "tool-executions"],
      });
    },
  });
  const page = (next: number) => {
    settle.reset();
    select(questions[next]?.id);
  };
  const busy = settle.isPending;
  const toggle = collapsed ? t("Expand questions") : t("Minimize questions");
  const preview = current?.questions[0]?.question;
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
  return (
    <>
      <span className="sr-only" aria-live="polite">
        {current
          ? t("Open questions: {{total}}", { total: questions.length })
          : ""}
      </span>
      {current && (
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
                {questions.length > 1 ? t("Questions") : t("Question")}
              </span>
              {collapsed && (
                <>
                  <span
                    className={styles.asyncQuestionCount}
                    aria-hidden="true"
                  >
                    {questions.length}
                  </span>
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
            {questions.length > 1 && (
              <div className={styles.asyncQuestionPagerGroup}>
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
                  {index + 1} / {questions.length}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("Next question")}
                  disabled={busy || index === questions.length - 1}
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
                if (complete && !busy)
                  settle.mutate({ id: current.id, answers: draft });
              }}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
                  event.preventDefault();
                  if (complete && !busy)
                    settle.mutate({ id: current.id, answers: draft });
                }
              }}
            >
              <div className={styles.asyncQuestionBody}>
                <QuestionInput
                  key={current.id}
                  request={{
                    request_id: current.id,
                    questions: current.questions.map(
                      ({ multiSelect, ...question }) => ({
                        ...question,
                        multi_select: multiSelect,
                      }),
                    ),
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
                <Button
                  type="submit"
                  size="sm"
                  disabled={!complete || busy}
                  aria-busy={busy}
                >
                  {busy && settle.variables?.answers
                    ? t("Sending…")
                    : t("Send answer")}
                </Button>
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
