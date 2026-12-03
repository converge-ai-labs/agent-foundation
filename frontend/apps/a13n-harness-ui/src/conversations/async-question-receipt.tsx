import { CaretDown, ChatText, Check, ListChecks } from "@phosphor-icons/react";
import { memo, useId, useState } from "react";
import { useTranslation } from "../i18n";
import { DebugId } from "../shell/debug";
import styles from "./tool-call.module.css";
import { record } from "./tool-presentation";

export type AsyncQuestionAnswer = {
  label: string;
  description?: string;
};

export type AsyncQuestionReceiptItem = {
  header: string;
  question: string;
  answers: AsyncQuestionAnswer[];
};

export type AsyncQuestionReceipt = {
  execution_id: string;
  questions: AsyncQuestionReceiptItem[];
  response?: string;
  truncated?: boolean;
};

const TOOL_COMPLETION_SOURCE = "tool_execution.completion";

export function asyncQuestionReceipts(
  metadata?: Record<string, unknown> | null,
): AsyncQuestionReceipt[] {
  if (!metadata || metadata.source_id !== TOOL_COMPLETION_SOURCE) return [];
  const harnessUi = metadata.harness_ui;
  if (!record(harnessUi) || !Array.isArray(harnessUi.question_receipts))
    return [];
  const receipts: AsyncQuestionReceipt[] = [];
  const seen = new Set<string>();
  for (const entry of harnessUi.question_receipts) {
    if (!record(entry) || typeof entry.execution_id !== "string") continue;
    const executionId = entry.execution_id.trim();
    if (!executionId || seen.has(executionId)) continue;
    const questions: AsyncQuestionReceiptItem[] = [];
    if (Array.isArray(entry.questions)) {
      for (const item of entry.questions) {
        if (
          !record(item) ||
          typeof item.header !== "string" ||
          typeof item.question !== "string"
        )
          continue;
        const answers: AsyncQuestionAnswer[] = [];
        if (Array.isArray(item.answers)) {
          for (const answer of item.answers) {
            if (
              !record(answer) ||
              typeof answer.label !== "string" ||
              !answer.label.trim()
            )
              continue;
            answers.push({
              label: answer.label,
              description:
                typeof answer.description === "string" &&
                answer.description.trim()
                  ? answer.description
                  : undefined,
            });
          }
        }
        questions.push({
          header: item.header,
          question: item.question,
          answers,
        });
      }
    }
    const response =
      typeof entry.response === "string" && entry.response.trim()
        ? entry.response
        : undefined;
    const truncated = entry.truncated === true;
    if (!questions.length && !response && !truncated) continue;
    seen.add(executionId);
    receipts.push({
      execution_id: executionId,
      questions,
      response,
      truncated: truncated || undefined,
    });
  }
  return receipts;
}

const MAX_PREVIEW_ROWS = 3;

export const AsyncQuestionReceiptCard = memo(function AsyncQuestionReceiptCard({
  receipt,
}: {
  receipt: AsyncQuestionReceipt;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const count = receipt.questions.length;
  const heading =
    count > 1
      ? t("Answered {{count}} questions", { count })
      : t("Answered question");
  const previewItems = receipt.questions
    .filter((item) => item.answers.length > 0)
    .slice(0, MAX_PREVIEW_ROWS);
  const hasPreview = previewItems.length > 0 || Boolean(receipt.response);

  return (
    <section
      className={styles.asyncQuestionReceipt}
      data-question-receipt-id={receipt.execution_id}
      data-open={open ? "true" : "false"}
      aria-label={heading}
    >
      <button
        type="button"
        className={styles.asyncQuestionReceiptToggle}
        aria-label={heading}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((current) => !current)}
      >
        <span className={styles.asyncQuestionReceiptTop}>
          <span className={styles.asyncQuestionReceiptTitle}>
            <ListChecks
              size={14}
              aria-hidden="true"
              className={styles.asyncQuestionReceiptIcon}
            />
            <span className={styles.asyncQuestionReceiptLabel}>{heading}</span>
          </span>
          <CaretDown
            size={13}
            aria-hidden="true"
            className={styles.asyncQuestionReceiptCaret}
          />
        </span>
        {!open && hasPreview && (
          <span className={styles.asyncQuestionReceiptPreview}>
            {previewItems.length > 0 ? (
              previewItems.map((item, index) => (
                <span
                  key={`${item.header}:${index}`}
                  className={styles.asyncQuestionReceiptPreviewRow}
                >
                  {item.header && (
                    <span className={styles.asyncQuestionReceiptPreviewTopic}>
                      {item.header}
                    </span>
                  )}
                  <span
                    className={
                      previewItems.length === 1
                        ? styles.asyncQuestionReceiptPreviewSingle
                        : styles.asyncQuestionReceiptPreviewValue
                    }
                  >
                    {item.answers.map((answer) => answer.label).join(", ")}
                  </span>
                </span>
              ))
            ) : (
              <span className={styles.asyncQuestionReceiptPreviewSingle}>
                {receipt.response}
              </span>
            )}
          </span>
        )}
      </button>
      {open && (
        <div id={panelId} className={styles.asyncQuestionReceiptBody}>
          <DebugId label={t("Execution")} value={receipt.execution_id} />
          {(receipt.questions.length > 0 || receipt.response) && (
            <dl className={styles.asyncQuestionReceiptList}>
              {receipt.questions.map((item, index) => {
                const compactChoices =
                  item.answers.length > 1 &&
                  item.answers.every((answer) => !answer.description);
                return (
                  <div
                    key={`${item.header}:${index}`}
                    className={styles.asyncQuestionReceiptItem}
                  >
                    <dt className={styles.asyncQuestionReceiptQuestion}>
                      <span className={styles.asyncQuestionReceiptHeader}>
                        {item.header}
                      </span>
                      {item.question && item.question !== item.header && (
                        <p className={styles.asyncQuestionReceiptPrompt}>
                          {item.question}
                        </p>
                      )}
                    </dt>
                    {item.answers.length > 0 && (
                      <dd
                        className={
                          compactChoices
                            ? styles.asyncQuestionReceiptChips
                            : styles.asyncQuestionReceiptAnswers
                        }
                      >
                        {item.answers.map((answer, answerIndex) =>
                          compactChoices ? (
                            <span
                              key={answerIndex}
                              className={styles.asyncQuestionReceiptChip}
                            >
                              <Check
                                size={11}
                                weight="bold"
                                aria-hidden="true"
                                className={styles.asyncQuestionReceiptCheck}
                              />
                              <span>{answer.label}</span>
                            </span>
                          ) : (
                            <div
                              key={answerIndex}
                              className={styles.asyncQuestionReceiptAnswer}
                            >
                              <Check
                                size={13}
                                weight="bold"
                                aria-hidden="true"
                                className={styles.asyncQuestionReceiptCheck}
                              />
                              <div
                                className={
                                  styles.asyncQuestionReceiptAnswerText
                                }
                              >
                                <p
                                  className={
                                    styles.asyncQuestionReceiptAnswerLabel
                                  }
                                >
                                  {answer.label}
                                </p>
                                {answer.description && (
                                  <p
                                    className={
                                      styles.asyncQuestionReceiptAnswerDescription
                                    }
                                  >
                                    {answer.description}
                                  </p>
                                )}
                              </div>
                            </div>
                          ),
                        )}
                      </dd>
                    )}
                  </div>
                );
              })}
              {receipt.response && (
                <div className={styles.asyncQuestionReceiptItem}>
                  <dt className={styles.asyncQuestionReceiptResponseHeader}>
                    <ChatText
                      size={13}
                      aria-hidden="true"
                      className={styles.asyncQuestionReceiptIcon}
                    />
                    <span className={styles.asyncQuestionReceiptHeader}>
                      {t("Response")}
                    </span>
                  </dt>
                  <dd className={styles.asyncQuestionReceiptAnswers}>
                    <p className={styles.asyncQuestionReceiptResponse}>
                      {receipt.response}
                    </p>
                  </dd>
                </div>
              )}
            </dl>
          )}
          {receipt.truncated && (
            <p className={styles.asyncQuestionReceiptNote}>
              {t("Some answer text was shortened for display.")}
            </p>
          )}
        </div>
      )}
    </section>
  );
});
