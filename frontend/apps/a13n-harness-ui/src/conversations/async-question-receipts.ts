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
