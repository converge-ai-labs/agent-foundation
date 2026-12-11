import {
  ArrowUpIcon,
  CaretDownIcon,
  CaretLeftIcon,
  CaretRightIcon,
  CaretUpIcon,
  QuestionIcon,
} from "@phosphor-icons/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../../auth/context";
import { useWorkspace } from "../../../layout/workspace";
import { data, type Schema } from "../../../shared/api";
import { ErrorNotice } from "../../../shared/feedback";
import { conversationQueries } from "../api";
import { QuestionResponse, readQuestions } from "./questions";
import styles from "./async-questions.module.css";

type Answer = Schema["SuccessfulResponse"];

export function AsyncQuestions({
  threadId,
  inert,
}: {
  threadId: string;
  inert?: boolean;
}) {
  const { t } = useTranslation();
  const client = useClient();
  const { workspace } = useWorkspace();
  const cache = useQueryClient();
  const region = useId();
  const [selected, select] = useState<string>();
  const [collapsed, setCollapsed] = useState(
    () => window.matchMedia?.("(max-height: 560px)").matches ?? false,
  );
  const query = conversationQueries(client, workspace.id).externalExecutions(
    threadId,
  );
  const executions = useQuery(query);
  const requests = (executions.data?.items ?? []).flatMap((execution) => {
    if (
      execution.external?.kind !== "ask_user_question" ||
      !execution.external.awaiting_response
    )
      return [];
    const questions = readQuestions(execution.external.arguments);
    return questions ? [{ id: execution.execution_id, questions }] : [];
  });
  const index = Math.max(
    0,
    requests.findIndex((request) => request.id === selected),
  );
  const action = useMutation({
    mutationFn: ({ id, answer }: { id: string; answer?: Answer }) => {
      const api = client.workspace(workspace.id);
      const params = { path: { thread_id: threadId, execution_id: id } };
      return answer
        ? api
            .POST(
              "/api/v1/threads/{thread_id}/tool-executions/{execution_id}/respond",
              { params, body: answer },
            )
            .then(data)
        : api
            .POST(
              "/api/v1/threads/{thread_id}/tool-executions/{execution_id}/cancel",
              { params },
            )
            .then(data);
    },
    onSuccess: (_, { id }) => {
      cache.setQueryData(
        query.queryKey,
        (page) =>
          page && {
            ...page,
            items: page.items.filter((item) => item.execution_id !== id),
          },
      );
    },
    onSettled: () => cache.invalidateQueries({ queryKey: query.queryKey }),
  });
  if (!requests.length) return null;
  const label = t("{{count}} open questions", { count: requests.length });
  return (
    <section
      className={styles.rail}
      aria-label={t("Asynchronous questions")}
      inert={inert}
    >
      <div className={styles.header}>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className={styles.toggle}
          aria-expanded={!collapsed}
          aria-controls={region}
          onClick={() => setCollapsed((value) => !value)}
        >
          <QuestionIcon size={15} aria-hidden="true" />
          <span aria-live="polite">{label}</span>
          {collapsed ? <CaretUpIcon size={13} /> : <CaretDownIcon size={13} />}
        </Button>
        {!collapsed && requests.length > 1 && (
          <div className={styles.pager}>
            <Button
              type="button"
              size="icon-xs"
              variant="ghost"
              aria-label={t("Previous question")}
              disabled={index === 0}
              onClick={() => select(requests[index - 1]?.id)}
            >
              <CaretLeftIcon size={14} />
            </Button>
            <span>
              {t("{{position}} of {{total}}", {
                position: index + 1,
                total: requests.length,
              })}
            </span>
            <Button
              type="button"
              size="icon-xs"
              variant="ghost"
              aria-label={t("Next question")}
              disabled={index === requests.length - 1}
              onClick={() => select(requests[index + 1]?.id)}
            >
              <CaretRightIcon size={14} />
            </Button>
          </div>
        )}
      </div>
      <div id={region} hidden={collapsed}>
        {requests.map(({ id, questions }, position) => (
          <QuestionCard
            key={id}
            questions={questions}
            hidden={position !== index}
            pending={action.isPending}
            submit={(answer) => action.mutate({ id, answer })}
          />
        ))}
        <ErrorNotice error={action.error} />
      </div>
    </section>
  );
}

function QuestionCard({
  questions,
  hidden,
  pending,
  submit,
}: {
  questions: NonNullable<ReturnType<typeof readQuestions>>;
  hidden: boolean;
  pending: boolean;
  submit: (answer?: Answer) => void;
}) {
  const { t } = useTranslation();
  const [answer, setAnswer] = useState<Answer>();
  return (
    <div hidden={hidden}>
      <div className={styles.questionBody} inert={pending}>
        <QuestionResponse
          questions={questions}
          allowSkip={false}
          onChange={({ action, value }) =>
            setAnswer(
              action === "respond"
                ? { status: "succeeded", value: JSON.parse(value) }
                : undefined,
            )
          }
        />
      </div>
      <div className={styles.actions}>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={pending}
          onClick={() => submit()}
        >
          {t("Dismiss", { context: "question" })}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={pending || !answer}
          onClick={() => submit(answer)}
        >
          <ArrowUpIcon size={14} weight="bold" aria-hidden="true" />
          <span>{t("Send")}</span>
        </Button>
      </div>
    </div>
  );
}
