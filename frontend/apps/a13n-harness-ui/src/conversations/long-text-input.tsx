import {
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { CaretDown } from "@phosphor-icons/react";
import { Button } from "a13n-ui";
import { useTranslation } from "../i18n";
import { ErrorNotice } from "../shell/ui";
import type { Schema, Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import {
  loadRetainedAttachment,
  prefetchRetainedAttachment,
} from "./attachment-cache";
import { triggerBlobDownload } from "./attachment-preview";
import {
  formatAttachmentSize,
  TEXT_PREVIEW_LIMIT,
} from "./attachment-preview-policy";
import styles from "./conversation.module.css";

const MARKDOWN_INPUT_LIMIT = 128 * 1024;
const LEGACY_PREVIEW_CHARS = 400;

export type LongTextInput = {
  attachment: Schema<"ThreadAttachment">;
  preview?: string;
  characters?: number;
};

export function prefetchLongText(
  transport: Transport | null,
  threadId: string | undefined,
  input: LongTextInput,
) {
  if (transport && threadId)
    prefetchRetainedAttachment(
      transport,
      threadId,
      input.attachment,
      "authored",
    );
}

export async function loadLongText(
  transport: Transport,
  threadId: string,
  attachmentId: string,
  signal?: AbortSignal,
) {
  const { authoredText } = await loadRetainedAttachment(
    transport,
    threadId,
    attachmentId,
    { decodeText: "authored", signal },
  );
  if (typeof authoredText !== "string")
    throw new Error("Retained input is not previewable UTF-8 text.");
  return authoredText;
}

function legacyPreview(text: string) {
  const cleaned = text
    .replace(/\r\n?/g, "\n")
    .replace(/\t/g, " ")
    // eslint-disable-next-line no-control-regex -- exclude controls from the display excerpt only
    .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, "")
    .replace(/\n(?: *\n)+/g, "\n\n")
    .trim();
  let preview = "";
  let boundary = 0;
  let characters = 0;
  for (const character of cleaned) {
    characters++;
    if (characters > LEGACY_PREVIEW_CHARS)
      return preview.slice(0, boundary).trimEnd() + "…";
    if (characters === LEGACY_PREVIEW_CHARS) boundary = preview.length;
    preview += character;
  }
  return preview;
}

export function LongTextTeaser({
  input,
  threadId,
}: {
  input: LongTextInput;
  threadId?: string;
}) {
  const { t, i18n } = useTranslation();
  const transport = useContext(TransportContext);
  const element = useRef<HTMLSpanElement>(null);
  const { preview, characters, attachment } = input;
  const { attachment_id: id, size } = attachment;
  const [fallback, setFallback] = useState("");
  useEffect(() => {
    if (
      preview ||
      !transport ||
      !threadId ||
      size > TEXT_PREVIEW_LIMIT ||
      !element.current
    )
      return;
    if (typeof IntersectionObserver === "undefined") return;
    const controller = new AbortController();
    const observer = new IntersectionObserver((entries) => {
      if (
        !entries.some((entry) => entry.isIntersecting) ||
        controller.signal.aborted
      )
        return;
      observer.disconnect();
      void loadLongText(transport, threadId, id, controller.signal)
        .then((text) => {
          if (!controller.signal.aborted) setFallback(legacyPreview(text));
        })
        .catch(() => {
          // Keep the attachment label in collapsed history; disclosure owns retry.
        });
    });
    observer.observe(element.current);
    return () => {
      observer.disconnect();
      controller.abort();
    };
  }, [preview, id, size, threadId, transport]);
  const count =
    characters === undefined
      ? formatAttachmentSize(size, i18n.language)
      : t("{{count, number}} chars", { count: characters });
  const text = preview || fallback;
  return (
    <span ref={element} className={text ? undefined : styles.longTextStatus}>
      {text || t("Long text · {{size}}", { size: count })}
    </span>
  );
}

export function InputDisclosure({
  expanded,
  contentId,
  preview,
  label,
  ariaLabel,
  characters,
  longText = false,
  onToggle,
  prefetch,
}: {
  expanded: boolean;
  contentId: string;
  preview?: ReactNode;
  label: string;
  ariaLabel?: string;
  characters?: number;
  longText?: boolean;
  onToggle: () => void;
  prefetch?: () => void;
}) {
  const { t } = useTranslation();
  const previewId = useId();
  const countId = useId();
  const description = [
    longText && preview ? previewId : "",
    characters !== undefined ? countId : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <button
      type="button"
      className={`${styles.threadMessageToggle}${longText ? ` ${styles.longTextToggle}` : ""}`}
      aria-label={ariaLabel ?? label}
      aria-describedby={description || undefined}
      aria-expanded={expanded}
      aria-controls={contentId}
      onPointerEnter={prefetch}
      onFocus={prefetch}
      onClick={onToggle}
    >
      {preview && (
        <span
          id={previewId}
          className={styles.threadMessagePreview}
          aria-hidden={longText ? undefined : true}
        >
          {preview}
        </span>
      )}
      <span className={styles.threadMessageToggleLabel}>
        {label}
        {characters !== undefined && (
          <span id={countId} className={styles.longTextCount}>
            {t("{{count, number}} chars", { count: characters })}
          </span>
        )}
        <CaretDown size={14} aria-hidden="true" />
      </span>
    </button>
  );
}

export function LongTextReader({
  input,
  threadId,
  renderText,
  onOpenPreview,
}: {
  input: LongTextInput;
  threadId?: string;
  renderText?: (text: string) => ReactNode;
  onOpenPreview?: () => void;
}) {
  const { t } = useTranslation();
  const transport = useContext(TransportContext);
  const { attachment_id: id, name, size } = input.attachment;
  const oversized = size > TEXT_PREVIEW_LIMIT;
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<
    { text: string } | { error: unknown } | undefined
  >();
  const [downloadError, setDownloadError] = useState<unknown>();
  const [downloading, setDownloading] = useState(false);
  const download = useRef<AbortController | null>(null);
  useEffect(() => () => download.current?.abort(), [transport, threadId, id]);
  useEffect(() => {
    if (!transport || !threadId || oversized) return;
    const controller = new AbortController();
    void loadLongText(transport, threadId, id, controller.signal).then(
      (text) => {
        if (!controller.signal.aborted) setResult({ text });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ error });
      },
    );
    return () => controller.abort();
  }, [transport, threadId, id, oversized, attempt]);

  const downloadText = async () => {
    if (!transport || !threadId) return;
    setDownloading(true);
    setDownloadError(undefined);
    const controller = new AbortController();
    download.current = controller;
    try {
      const { blob } = await loadRetainedAttachment(transport, threadId, id, {
        signal: controller.signal,
      });
      if (!controller.signal.aborted) triggerBlobDownload(blob, name);
    } catch (error) {
      if (!controller.signal.aborted) setDownloadError(error);
    } finally {
      if (!controller.signal.aborted) setDownloading(false);
    }
  };
  const failed = result && "error" in result;
  return (
    <div className={styles.longTextExpanded}>
      {!transport || !threadId ? (
        <p className={styles.longTextStatus}>
          {t("Long text is unavailable here.")}
        </p>
      ) : oversized ? (
        <p className={styles.longTextStatus}>
          {t(
            "Inline preview is limited to 512 KiB. Download to read the full message.",
          )}
        </p>
      ) : !result ? (
        <p role="status" className={styles.longTextStatus}>
          {t("Loading message…")}
        </p>
      ) : "error" in result ? (
        <ErrorNotice
          inline
          error={result.error}
          message={t("Could not load the full message.")}
          retry={() => {
            setResult(undefined);
            setAttempt(attempt + 1);
          }}
        />
      ) : (
        <div
          className={`${styles.longTextReader} a13n-scrollbar`}
          tabIndex={0}
          role="region"
          aria-label={t("Full message")}
        >
          {renderText && size <= MARKDOWN_INPUT_LIMIT ? (
            renderText(result.text)
          ) : (
            <span className={styles.inputText}>{result.text}</span>
          )}
        </div>
      )}
      {onOpenPreview && (
        <div className={styles.longTextActions}>
          {(oversized || failed) && (
            <Button
              size="sm"
              variant="ghost"
              loading={downloading}
              onClick={downloadText}
            >
              {t("Download")}
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={onOpenPreview}>
            {oversized ? t("Open details") : t("Open in viewer")}
          </Button>
        </div>
      )}
      <ErrorNotice inline error={downloadError} />
    </div>
  );
}

export function LongTextDisclosure({
  input,
  threadId,
  renderText,
  onOpenPreview,
}: Parameters<typeof LongTextReader>[0]) {
  const { t } = useTranslation();
  const transport = useContext(TransportContext);
  const [expanded, setExpanded] = useState(false);
  const contentId = useId();
  return (
    <div className={styles.longTextPart}>
      <InputDisclosure
        longText
        expanded={expanded}
        contentId={contentId}
        label={expanded ? t("Show less") : t("Show full message")}
        characters={expanded ? undefined : input.characters}
        preview={
          expanded ? undefined : (
            <LongTextTeaser input={input} threadId={threadId} />
          )
        }
        onToggle={() => setExpanded(!expanded)}
        prefetch={() => prefetchLongText(transport, threadId, input)}
      />
      <div id={contentId} hidden={!expanded}>
        {expanded && (
          <LongTextReader {...{ input, threadId, renderText, onOpenPreview }} />
        )}
      </div>
    </div>
  );
}
