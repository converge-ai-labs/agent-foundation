import { SavedDisplayContent } from "./display-content";
import type { DisplayContentTarget } from "./display-projection";
import { record } from "./tool-presentation";
import { useTranslation } from "../i18n";
import { MessageText } from "./message-text";
import { markdownPreview } from "./markdown-preview";
import type { ContextState } from "./stream";
import styles from "./conversation.module.css";

const preview = (text: string) =>
  markdownPreview(
    text.replace(
      /^#{1,6}\s+(?:context summary|summary|compact summary)\s*$/gim,
      "",
    ),
  );

export function ContextActivity({
  context,
  text,
  state,
  diagnostics,
  target,
}: {
  context: "handoff" | "compaction";
  text: string;
  state?: ContextState;
  diagnostics?: string[];
  target?: DisplayContentTarget;
}) {
  const { t } = useTranslation();
  // The reducer reports the operation state; backend diagnostics travel beside
  // it and keep their original values.
  const states: Record<ContextState, string> = {
    "summary-ready": t("Summary ready"),
    prepared: t("Prepared"),
    completed: t("Completed"),
    failed: t("Failed"),
    cancelled: t("Cancelled"),
    "in-progress": t("In progress"),
  };
  const excerpt = text || (target ? diagnostics?.[0] : undefined);
  return (
    <details className={styles.contextActivity} data-kind={context}>
      <summary>
        <span>
          {context === "handoff" ? t("Summary") : t("Compact Summary")}
        </span>
        <span className={styles.contextStatus}>
          {state
            ? [states[state], ...(target ? [] : (diagnostics ?? []))].join(
                " - ",
              )
            : text
              ? t("Saved")
              : t("In progress")}
        </span>
        {excerpt && (
          <span className={styles.contextPreview}>{preview(excerpt)}</span>
        )}
      </summary>
      {target ? (
        <SavedDisplayContent
          target={target}
          preview={{ text, diagnostics }}
          select={(value) => {
            if (typeof value === "string") return { text: value, diagnostics };
            if (!record(value)) return;
            const event = record(value.event) ? value.event : value;
            const summary =
              typeof event.summary === "string" ? event.summary : undefined;
            const error =
              typeof event.error === "string" ? event.error : undefined;
            if (summary !== undefined || error !== undefined)
              return {
                text: summary ?? "",
                diagnostics: error ? [error] : undefined,
              };
          }}
          render={({ text, diagnostics }) => (
            <>
              {text && <MessageText text={text} />}
              {diagnostics?.map((error, index) => (
                <p key={index} className={styles.contextDiagnostic}>
                  {error}
                </p>
              ))}
            </>
          )}
        />
      ) : (
        text && <MessageText text={text} />
      )}
    </details>
  );
}
