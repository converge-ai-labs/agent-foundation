import { useTranslation } from "../i18n";
import {
  createContext,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "a13n-ui";
import { ChatCircleText, Check } from "@phosphor-icons/react";
import { ComposerDrafts } from "../conversations/composer";
import { attachmentSelections } from "../conversations/inline-attachments";
import { result, type Schema, type Transport } from "../transport/client";
import { useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { type FileObservation, type LineRange } from "./buffer";
import styles from "./native.module.css";

class CaptureError extends Error {}

const ADDED_FEEDBACK_MS = 1600;

// Bot's queue accepts text, not attachment captures.
export function canCaptureThread(threadId?: string): threadId is string {
  return Boolean(threadId && threadId !== "thread_bot");
}

export const ReturnToChat = createContext<() => void>(() => {});

export type CaptureSource =
  { file: FileObservation } | { diff: Schema<"GitDiff"> };
export function captureSource(
  transport: Transport,
  threadId: string,
  source: CaptureSource,
  range?: LineRange,
) {
  if ("file" in source)
    return result(
      transport.client.POST("/api/threads/{thread_id}/host-file-captures", {
        params: { path: { thread_id: threadId } },
        body: {
          path: source.file.entry.path,
          expected_revision: source.file.entry.revision,
          ...range,
        },
      }),
    );
  return result(
    transport.client.POST("/api/threads/{thread_id}/host-git-captures", {
      params: { path: { thread_id: threadId } },
      body: {
        repository_path: source.diff.repository.root,
        path: source.diff.path,
        comparison: source.diff.comparison,
        expected_revision: source.diff.revision,
        ...range,
      },
    }),
  );
}
function localizeCaptureError(
  error: unknown,
  t: ReturnType<typeof useTranslation>["t"],
) {
  if (!(error instanceof CaptureError)) return error;
  const messages: Record<string, string> = {
    "Reconnect the chat's shared input before capturing context.": t(
      "Reconnect the chat's shared input before capturing context.",
    ),
    "Remove an attachment first (limit: eight).": t(
      "Remove an attachment first (limit: eight).",
    ),
    "The shared draft changed. Rejoin it before attaching this content.": t(
      "The shared draft changed. Rejoin it before attaching this content.",
    ),
    "The draft already has eight attachments. Remove one to add this content.":
      t(
        "The draft already has eight attachments. Remove one to add this content.",
      ),
  };
  return messages[error.message] ? new Error(messages[error.message]) : error;
}

function useCaptureContext(
  source: CaptureSource | undefined,
  threadId: string | undefined,
  reportError?: (error: unknown) => void,
) {
  const { t } = useTranslation();
  const transport = useTransport();
  const currentThread = useRef(threadId);
  currentThread.current = threadId;
  const drafts = useContext(ComposerDrafts);
  const queries = useQueryClient();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [added, setAdded] = useState(false);
  useEffect(() => {
    if (!added) return;
    const timer = window.setTimeout(() => setAdded(false), ADDED_FEEDBACK_MS);
    return () => window.clearTimeout(timer);
  }, [added]);
  const capture = async (range?: LineRange) => {
    if (!canCaptureThread(threadId) || !source || pending) return;
    const draft = drafts.get(threadId);
    setPending(true);
    setError(null);
    reportError?.(null);
    setAdded(false);
    try {
      if (!draft?.synchronized || draft.replacement)
        throw new CaptureError(
          "Reconnect the chat's shared input before capturing context.",
        );
      if (attachmentSelections(draft.doc).length >= 8)
        throw new CaptureError("Remove an attachment first (limit: eight).");
      const incarnation = draft.draftId;
      const captured = await captureSource(transport, threadId, source, range);
      if (
        !draft.synchronized ||
        draft.draftId !== incarnation ||
        draft.replacement
      )
        throw new CaptureError(
          "The shared draft changed. Rejoin it before attaching this content.",
        );
      if (attachmentSelections(draft.doc).length >= 8)
        throw new CaptureError(
          "The draft already has eight attachments. Remove one to add this content.",
        );
      const attachment = captured.attachment;
      queries.setQueryData(
        ["thread", threadId, "attachment", attachment.attachment_id],
        attachment,
      );
      draft.addAttachment(attachment.attachment_id);
      if (currentThread.current === threadId) setAdded(true);
    } catch (failure) {
      if (currentThread.current === threadId) {
        if (reportError) reportError(localizeCaptureError(failure, t));
        else setError(failure);
      }
    } finally {
      setPending(false);
    }
  };
  const displayedError = useMemo(
    () => localizeCaptureError(error, t),
    [error, t],
  );
  return { pending, added, displayedError, capture };
}

type CaptureActionProps = {
  source?: CaptureSource;
  threadId?: string;
  disabled?: boolean;
  range?: LineRange;
  selectionKey?: string;
  title?: string;
  label?: string;
  disabledReason?: string;
  iconOnly?: boolean;
  onError?: (error: unknown) => void;
  retainErrorOnUnmount?: boolean;
  floating?: boolean;
  onAdded?: () => void;
};

export function CaptureAction(props: CaptureActionProps) {
  const { source, threadId, range, selectionKey } = props;
  if (
    !canCaptureThread(threadId) ||
    (source && "diff" in source && source.diff.presentation !== "text")
  )
    return null;
  const entry = source && ("file" in source ? source.file.entry : source.diff);
  // Reset feedback when the thread, reviewed revision, or exact selection changes.
  return (
    <CaptureButton
      key={JSON.stringify([
        threadId,
        entry?.path,
        entry?.revision,
        selectionKey ?? [range?.start_line, range?.end_line],
      ])}
      {...props}
    />
  );
}

function CaptureButton({
  source,
  threadId,
  disabled,
  range,
  title,
  label,
  disabledReason,
  iconOnly = false,
  onError,
  retainErrorOnUnmount = false,
  floating = false,
  onAdded,
}: CaptureActionProps) {
  const { t } = useTranslation();
  const reasonId = useId();
  const errorCallback = useRef(onError);
  errorCallback.current = onError;
  const { pending, added, displayedError, capture } = useCaptureContext(
    source,
    threadId,
    retainErrorOnUnmount
      ? (error) => errorCallback.current?.(error)
      : undefined,
  );
  useEffect(() => {
    if (!retainErrorOnUnmount) errorCallback.current?.(displayedError);
  }, [displayedError, retainErrorOnUnmount]);
  useEffect(
    () => () => {
      if (!retainErrorOnUnmount) errorCallback.current?.(null);
    },
    [retainErrorOnUnmount],
  );
  const addedCallback = useRef(onAdded);
  addedCallback.current = onAdded;
  useEffect(() => {
    if (added) addedCallback.current?.();
  }, [added]);
  return (
    <div className={styles.captureAction} title={disabledReason}>
      <Button
        size={iconOnly ? "icon-sm" : "sm"}
        variant="ghost"
        aria-label={iconOnly ? (label ?? t("Add to chat")) : undefined}
        title={disabledReason ? undefined : (title ?? label)}
        aria-describedby={disabledReason ? reasonId : undefined}
        disabled={disabled || pending || !source}
        loading={pending}
        onClick={() => void capture(range)}
      >
        {iconOnly ? (
          added ? (
            <Check aria-hidden />
          ) : (
            <ChatCircleText aria-hidden />
          )
        ) : (
          <>
            {added ? <Check aria-hidden /> : <ChatCircleText aria-hidden />}
            {floating ? (
              <span className={styles.captureLabel}>
                <span aria-hidden="true">
                  {added ? t("Add to chat") : t("Added")}
                </span>
                <span>{added ? t("Added") : t("Add to chat")}</span>
              </span>
            ) : added ? (
              t("Added")
            ) : (
              t("Add to chat")
            )}
          </>
        )}
      </Button>
      {disabledReason && (
        <span id={reasonId} className={styles.srOnly}>
          {disabledReason}
        </span>
      )}
      <span role="status" className={styles.srOnly}>
        {added ? t("Added to chat.") : ""}
      </span>
      {!onError && displayedError != null && (
        <div className={styles.captureFeedback}>
          <ErrorNotice inline error={displayedError} />
        </div>
      )}
    </div>
  );
}

export function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
