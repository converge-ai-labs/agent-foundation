import { CaretRight } from "@phosphor-icons/react";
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

  return (
    <section
      className={styles.asyncQuestionReceipt}
      data-question-receipt-id={receipt.execution_id}
      aria-label={heading}
    >
      <button
        type="button"
        className={styles.asyncQuestionReceiptToggle}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen((current) => !current)}
      >
        <span className={styles.asyncQuestionReceiptLabel}>{heading}</span>
        <CaretRight
          size={12}
          aria-hidden="true"
          className={styles.asyncQuestionReceiptCaret}
        />
      </button>
      {open && (
        <div id={panelId} className={styles.asyncQuestionReceiptBody}>
          <DebugId label={t("Execution")} value={receipt.execution_id} />
          {(receipt.questions.length > 0 || receipt.response) && (
            <dl className={styles.asyncQuestionReceiptList}>
              {receipt.questions.map((item, index) => (
                <div key={`${item.header}:${index}`}>
                  <dt>
                    <span className={styles.questionHeader}>{item.header}</span>
                    {item.question && item.question !== item.header && (
                      <p className={styles.questionText}>{item.question}</p>
                    )}
                  </dt>
                  <dd>
                    {item.answers.map((answer, answerIndex) => (
                      <div key={answerIndex}>
                        <p className={styles.answerLabel}>{answer.label}</p>
                        {answer.description && (
                          <p className={styles.answerDescription}>
                            {answer.description}
                          </p>
                        )}
                      </div>
                    ))}
                  </dd>
                </div>
              ))}
              {receipt.response && (
                <div>
                  <dt>
                    <span className={styles.questionHeader}>
                      {t("Response")}
                    </span>
                  </dt>
                  <dd>
                    <div>
                      <p className={styles.answerLabel}>{receipt.response}</p>
                    </div>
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
