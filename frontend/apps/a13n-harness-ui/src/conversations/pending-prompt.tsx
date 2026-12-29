import { useMemo, useState, useSyncExternalStore } from "react";
import { useQueries } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { copyText } from "../platform";
import { result, type Schema, type Transport } from "../transport/client";
import type { ThreadDraft } from "./draft";
import styles from "./conversation.module.css";

export function usePendingAttachments(
  transport: Transport,
  threadId: string,
  pending: Schema<"PendingPromptView"> | null | undefined,
) {
  const ids = useMemo(
    () => [
      ...new Set(
        pending?.parts.flatMap((part) =>
          typeof part === "string" ? [] : [part.attachment_id],
        ),
      ),
    ],
    [pending],
  );
  return useQueries({
    queries: ids.map((id) => ({
      queryKey: ["thread", threadId, "attachment", id],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        result(
          transport.client.GET(
            "/api/threads/{thread_id}/attachments/{attachment_id}/metadata",
            {
              params: { path: { thread_id: threadId, attachment_id: id } },
              signal,
            },
          ),
        ),
      staleTime: Infinity,
    })),
    combine: (attachments) =>
      new Map(
        attachments.flatMap(({ data }) =>
          data ? [[data.attachment_id, data] as const] : [],
        ),
      ),
  });
}

export function PendingPromptActions({
  draft,
  prompt,
  restore,
  retry,
  retryDisabled,
}: {
  draft: ThreadDraft;
  prompt: Schema<"PendingPromptView">;
  restore?: (append: boolean) => Promise<void>;
  retry?: () => void;
  retryDisabled?: boolean;
}) {
  const { t } = useTranslation();
  const [copy, setCopy] = useState<"idle" | "copied" | "error">("idle");
  const [restoring, setRestoring] = useState(false);
  const append = useSyncExternalStore(
    draft.subscribe,
    () => draft.doc.getText("text").length > 0 || draft.annotations.length > 0,
  );
  const locked = useSyncExternalStore(
    draft.subscribe,
    () =>
      draft.submission.kind === "pending" ||
      draft.submission.kind === "unknown" ||
      !!draft.replacement,
  );
  const text = prompt.parts.filter((part) => typeof part === "string").join("");
  return (
    <>
      {retry && (
        <Button variant="outline" disabled={retryDisabled} onClick={retry}>
          {t("Retry")}
        </Button>
      )}
      {!!text && (
        <Button
          variant="ghost"
          onClick={() => {
            void copyText(text).then(
              () => setCopy("copied"),
              () => setCopy("error"),
            );
          }}
        >
          {copy === "copied" ? t("Copied") : t("Copy")}
        </Button>
      )}
      {restore && (
        <Button
          variant="ghost"
          disabled={restoring || locked}
          onClick={() => {
            setRestoring(true);
            void restore(append).finally(() => setRestoring(false));
          }}
        >
          {append ? t("Append to composer") : t("Restore to composer")}
        </Button>
      )}
      {copy === "error" && (
        <span role="status" className={styles.composerConnection}>
          {t("Couldn't copy text.")}
        </span>
      )}
    </>
  );
}
