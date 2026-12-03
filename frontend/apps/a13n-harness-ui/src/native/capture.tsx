import { useTranslation } from "../i18n";
import {
  createContext,
  useContext,
  useEffect,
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
import {
  supportsLineRanges,
  type FileObservation,
  type LineRange,
} from "./buffer";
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
function useCaptureContext(source: CaptureSource, threadId?: string) {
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
    setAdded(false);
    setError(null);
  }, [threadId]);
  useEffect(() => {
    if (!added) return;
    const timer = window.setTimeout(() => setAdded(false), ADDED_FEEDBACK_MS);
    return () => window.clearTimeout(timer);
  }, [added]);
  const available = canCaptureThread(threadId);
  const capture = async (range?: LineRange) => {
    if (!threadId || !available || pending) return false;
    const draft = drafts.get(threadId);
    if (!draft) return false;
    setPending(true);
    setError(null);
    setAdded(false);
    try {
      if (!draft.synchronized || draft.replacement)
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
      if (currentThread.current === threadId) {
        setAdded(true);
        return true;
      }
      return false;
    } catch (failure) {
      if (currentThread.current === threadId) setError(failure);
      return false;
    } finally {
      setPending(false);
    }
  };
  const displayedError = useMemo(() => {
    if (!(error instanceof CaptureError)) return error;
    const localErrors: Record<string, string> = {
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
    return localErrors[error.message]
      ? new Error(localErrors[error.message])
      : error;
  }, [error, t]);
  return { available, pending, added, displayedError, capture };
}

type DiffCaptureProps = {
  source: { diff: Schema<"GitDiff"> };
  threadId?: string;
  disabled?: boolean;
  range?: LineRange;
  selectionKey?: string;
  title?: string;
  iconOnly?: boolean;
  onError?: (error: unknown) => void;
  onAdded?: () => void;
};

export function DiffCaptureAction(props: DiffCaptureProps) {
  const { source, threadId, range, selectionKey } = props;
  if (!canCaptureThread(threadId) || source.diff.presentation !== "text")
    return null;
  // Reset feedback when the thread, reviewed revision, or exact selection changes.
  return (
    <DiffCaptureButton
      key={JSON.stringify([
        threadId,
        source.diff.revision,
        selectionKey ?? [range?.start_line, range?.end_line],
      ])}
      {...props}
    />
  );
}

function DiffCaptureButton({
  source,
  threadId,
  disabled,
  range,
  title,
  iconOnly = false,
  onError,
  onAdded,
}: DiffCaptureProps) {
  const { t } = useTranslation();
  const { pending, added, displayedError, capture } = useCaptureContext(
    source,
    threadId,
  );
  const errorCallback = useRef(onError);
  errorCallback.current = onError;
  useEffect(() => {
    errorCallback.current?.(displayedError);
  }, [displayedError]);
  useEffect(() => () => errorCallback.current?.(null), []);
  const handleCapture = async () => {
    if (await capture(range)) onAdded?.();
  };
  return (
    <div className={styles.diffCaptureAction}>
      <Button
        size={iconOnly ? "icon-sm" : "sm"}
        variant="ghost"
        aria-label={iconOnly ? t("Add to chat") : undefined}
        title={title ?? (iconOnly ? t("Add to chat") : undefined)}
        disabled={disabled || pending}
        loading={pending}
        onClick={() => void handleCapture()}
      >
        {iconOnly ? (
          added ? (
            <Check aria-hidden />
          ) : (
            <ChatCircleText aria-hidden />
          )
        ) : added ? (
          <>
            <Check aria-hidden />
            {t("Added")}
          </>
        ) : (
          <>
            <ChatCircleText aria-hidden />
            {t("Add to chat")}
          </>
        )}
      </Button>
      <span role="status" className={styles.srOnly}>
        {added ? t("Added to chat.") : ""}
      </span>
      {!onError && displayedError != null && (
        <div className={styles.diffCaptureFeedback}>
          <ErrorNotice inline error={displayedError} />
        </div>
      )}
    </div>
  );
}

export function CaptureContext({
  source,
  threadId,
  disabled,
  selection,
}: {
  source: { file: FileObservation };
  threadId?: string;
  disabled?: boolean;
  selection?: LineRange;
}) {
  const { t } = useTranslation();
  const { available, pending, added, displayedError, capture } =
    useCaptureContext(source, threadId);
  const range =
    source.file.presentation === "text" &&
    supportsLineRanges(source.file.text ?? "")
      ? selection
      : undefined;
  if (threadId && !available) return null;
  return (
    <section
      className={styles.compactCapture}
      aria-label={t("Capture reviewed context")}
    >
      <Button
        variant="outline"
        size="sm"
        disabled={!available || disabled || pending}
        onClick={() => void capture(range)}
        loading={pending}
      >
        {added ? <Check aria-hidden /> : <ChatCircleText aria-hidden />}
        {t("Add to chat")}
      </Button>
      {added && <small role="status">{t("Added to chat.")}</small>}
      <ErrorNotice error={displayedError} />
    </section>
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
