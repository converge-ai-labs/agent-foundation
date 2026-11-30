import { useState } from "react";
import { Input } from "a13n-ui";
import { useTranslation } from "../i18n";
import { TextField } from "../shell/ui";
import type { Schema } from "../transport/client";
import type { DecisionResponse } from "./decision-inputs";
import styles from "./conversation.module.css";

export type QuestionDraft = Record<string, string | string[]>;

export function QuestionInput({
  request,
  onChange,
  draft,
  onDraftChange,
  compact = false,
  hideHeader = false,
}: {
  request: Pick<
    Schema<"StructuredQuestionRequestView">,
    "request_id" | "questions"
  >;
  draft?: QuestionDraft;
  onDraftChange?: (next: QuestionDraft) => void;
  onChange?: (
    response: Extract<DecisionResponse, { kind?: "question" }> | undefined,
  ) => void;
  compact?: boolean;
  hideHeader?: boolean;
}) {
  const { t } = useTranslation();
  const [localAnswers, setAnswers] = useState<QuestionDraft>({});
  const answers = draft ?? localAnswers;
  const answer = (question: string, value: string | string[]) => {
    const next = { ...answers, [question]: value };
    if (onDraftChange) onDraftChange(next);
    else setAnswers(next);
    if (
      request.questions.every((item) =>
        typeof next[item.question] === "string"
          ? (next[item.question] as string).trim()
          : (next[item.question] as string[] | undefined)?.length,
      )
    )
      onChange?.({
        kind: "question",
        request_id: request.request_id,
        answers: next,
      });
    else onChange?.(undefined);
  };
  return (
    <div className={styles.form}>
      {request.questions.map((question) => {
        const customValue =
          typeof answers[question.question] === "string" &&
          !question.options.some(
            (option) => option.label === answers[question.question],
          )
            ? (answers[question.question] as string)
            : "";
        return (
          <fieldset key={question.question} className={styles.question}>
            {(!hideHeader || question.multi_select) && (
              <legend>
                {!hideHeader && <span>{question.header}</span>}
                {!hideHeader && question.multi_select && (
                  <span aria-hidden="true"> · </span>
                )}
                {question.multi_select && <span>{t("Select multiple")}</span>}
              </legend>
            )}
            <p>{question.question}</p>
            {question.options.map((option) => (
              <label key={option.label} className={styles.answerOption}>
                <input
                  type={question.multi_select ? "checkbox" : "radio"}
                  name={`${request.request_id}:${question.question}`}
                  checked={
                    question.multi_select
                      ? Array.isArray(answers[question.question]) &&
                        answers[question.question].includes(option.label)
                      : answers[question.question] === option.label
                  }
                  onChange={(event) => {
                    if (!question.multi_select)
                      answer(question.question, option.label);
                    else {
                      const selected = Array.isArray(answers[question.question])
                        ? (answers[question.question] as string[])
                        : [];
                      answer(
                        question.question,
                        event.target.checked
                          ? [...selected, option.label]
                          : selected.filter((value) => value !== option.label),
                      );
                    }
                  }}
                />
                <span>
                  <strong>{option.label}</strong>{" "}
                  <small>{option.description}</small>
                </span>
              </label>
            ))}
            {compact ? (
              <div className={styles.customAnswer}>
                <Input
                  aria-label={t("Type another answer…")}
                  placeholder={t("Type another answer…")}
                  value={customValue}
                  onChange={(event) =>
                    answer(question.question, event.target.value)
                  }
                />
              </div>
            ) : (
              <TextField
                label={t("Or write your own answer")}
                value={customValue}
                onChange={(value) => answer(question.question, value)}
              />
            )}
          </fieldset>
        );
      })}
    </div>
  );
}
