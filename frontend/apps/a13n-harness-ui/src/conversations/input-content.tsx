import {
  useContext,
  createContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useTranslation } from "../i18n";
import { Button, Popover, PopoverPopup, PopoverTrigger } from "a13n-ui";
import { Link } from "react-router";
import { ArrowUpRight, Chats } from "@phosphor-icons/react";
import { MessageActionButton, MessageBranches } from "./message-branch";
import { MessageEditEditor, type InlineEdit } from "./message-edit";
import { CopyMessage } from "./copy-message";
import { SavedDisplayText, useDisplayTextLoader } from "./display-content";
import type { DisplayContentTarget } from "./display-projection";
import { retainedSkillSpans, skillDisplayName } from "./skill-references";
import skillStyles from "./skill-chip.module.css";
import type { Schema } from "../transport/client";
import {
  TransportContext,
  useCanLinkThread,
  useGuestAccess,
  useTransport,
} from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import styles from "./conversation.module.css";
import attachmentStyles from "./inline-attachment.module.css";
import { RetainedImagePreview } from "./image-preview";
import { AttachmentThumbnail } from "./attachment-thumbnail";
import {
  AttachmentPreviewSheet,
  attachmentTargetIdentity,
  triggerBlobDownload,
  type AttachmentPreviewTarget,
} from "./attachment-preview";
import {
  loadRetainedAttachment,
  prefetchRetainedAttachment,
} from "./attachment-cache";
import {
  isInlineImageAttachment,
  TEXT_PREVIEW_LIMIT,
} from "./attachment-preview-policy";
import {
  InputDisclosure,
  LongTextDisclosure,
  LongTextReader,
  LongTextTeaser,
  loadLongText,
  prefetchLongText,
  type LongTextInput,
} from "./long-text-input";

export const ChildInputLabels = createContext(false);

export type InputPart = {
  kind: string;
  text?: string | null;
  value?: unknown;
  text_truncated?: boolean;
  textTarget?: DisplayContentTarget;
  metadata?: Record<string, unknown> | null;
};
function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function threadMessage(metadata: InputPart["metadata"]) {
  const ui = metadata?.harness_ui;
  const source = object(ui) ? ui.thread_message : undefined;
  if (
    !object(source) ||
    typeof source.source_thread_id !== "string" ||
    !source.source_thread_id.trim()
  )
    return undefined;
  return {
    id: source.source_thread_id,
    title:
      typeof source.source_thread_title === "string"
        ? source.source_thread_title.trim()
        : "",
  };
}

export function inputAttachment(metadata: InputPart["metadata"]) {
  const ui = metadata?.harness_ui;
  const attachment = object(ui) ? ui.attachment : undefined;
  return object(attachment) &&
    typeof attachment.attachment_id === "string" &&
    typeof attachment.name === "string" &&
    typeof attachment.media_type === "string" &&
    typeof attachment.size === "number"
    ? (attachment as Schema<"ThreadAttachment">)
    : undefined;
}
export function inputLongText(
  metadata: InputPart["metadata"],
  attachment = inputAttachment(metadata),
): LongTextInput | undefined {
  const ui = metadata?.harness_ui;
  if (
    !object(ui) ||
    ui.long_text !== true ||
    !attachment?.attachment_id ||
    !attachment.name ||
    !attachment.media_type ||
    !Number.isSafeInteger(attachment.size) ||
    attachment.size < 0
  )
    return;
  return {
    attachment,
    preview:
      typeof metadata?.preview === "string"
        ? metadata.preview.trim()
        : undefined,
    characters:
      typeof ui.characters === "number" &&
      Number.isSafeInteger(ui.characters) &&
      ui.characters >= 0
        ? ui.characters
        : undefined,
  };
}

function Attachment({
  threadId,
  attachment,
  related,
  onOpenPreview,
}: {
  threadId: string;
  attachment: Schema<"ThreadAttachment">;
  related: InputPart[];
  onOpenPreview?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const transport = useTransport();
  const image = isInlineImageAttachment(attachment.media_type);
  const [preview, setPreview] = useState(false);
  const download = useRef<AbortController | null>(null);
  useEffect(
    () => () => download.current?.abort(),
    [transport, threadId, attachment.attachment_id],
  );
  const [error, setError] = useState<unknown>();
  const [loading, setLoading] = useState(false);

  if (!image) {
    const prefetch = () =>
      prefetchRetainedAttachment(transport, threadId, attachment);
    return (
      <span className={attachmentStyles.inlineAttachment}>
        <button
          type="button"
          className={attachmentStyles.inlineAttachmentOpen}
          title={attachment.name}
          onPointerEnter={prefetch}
          onFocus={prefetch}
          onClick={() => onOpenPreview?.()}
        >
          <span>{attachment.name}</span>
        </button>
      </span>
    );
  }

  const details = (
    <Popover>
      <PopoverTrigger
        render={<Button variant="ghost" size="sm" />}
        title={attachment.name}
      >
        <span>{t("Attachment details")}</span>
      </PopoverTrigger>
      <PopoverPopup align="start">
        <div className={styles.inputAttachmentDetails}>
          <small>
            {attachment.media_type} -{" "}
            {t("{{size}} bytes", {
              size: attachment.size.toLocaleString(i18n.language),
            })}
          </small>
          {attachment.source && (
            <details>
              <summary>{t("Source and revision")}</summary>
              <pre className={styles.code}>
                {JSON.stringify(attachment.source, null, 2)}
              </pre>
            </details>
          )}
          <Button
            variant="ghost"
            loading={loading}
            onClick={() => {
              setLoading(true);
              setError(undefined);
              download.current?.abort();
              const controller = new AbortController();
              download.current = controller;
              void loadRetainedAttachment(
                transport,
                threadId,
                attachment.attachment_id,
                { signal: controller.signal },
              )
                .then((entry) => {
                  if (!controller.signal.aborted)
                    triggerBlobDownload(entry.blob, attachment.name);
                })
                .catch((failure) => {
                  if (!controller.signal.aborted) setError(failure);
                })
                .finally(() => {
                  if (!controller.signal.aborted) setLoading(false);
                });
            }}
          >
            {t("Download")}
          </Button>
          <details className={styles.rawSource}>
            <summary>{t("What the model sees")}</summary>
            {related.map((item, offset) => (
              <pre key={offset} className={styles.code}>
                {item.text || JSON.stringify(item.value, null, 2)}
              </pre>
            ))}
          </details>
          <ErrorNotice error={error} />
        </div>
      </PopoverPopup>
    </Popover>
  );
  return (
    <span className={styles.sentImage}>
      <button
        type="button"
        onClick={() => setPreview(true)}
        aria-label={t("Preview {{name}}", { name: attachment.name })}
        title={attachment.name}
      >
        <AttachmentThumbnail threadId={threadId} attachment={attachment} />
        <span>{attachment.name}</span>
      </button>
      {preview && (
        <RetainedImagePreview
          threadId={threadId}
          attachment={attachment}
          actions={details}
          close={() => setPreview(false)}
        />
      )}
    </span>
  );
}
function Media({ part }: { part: InputPart }) {
  const { t } = useTranslation();
  let content = part.value;
  if (content === undefined && part.text) {
    try {
      content = JSON.parse(part.text);
    } catch {
      /* TextContent can deliberately be marked as media. */
    }
  }
  if (!object(content))
    return (
      <pre className={styles.code}>
        {part.text || t("Media content unavailable.")}
      </pre>
    );
  const url =
    typeof content.url === "string" && /^https?:\/\//i.test(content.url)
      ? content.url
      : undefined;
  return (
    <div className={styles.attachmentCard}>
      <strong>
        {typeof content.kind === "string" ? content.kind : t("Media")}
      </strong>
      <small>
        {typeof content.media_type === "string"
          ? content.media_type
          : t("Media reference")}
      </small>
      {url ? (
        <a href={url} target="_blank" rel="noopener noreferrer">
          {t("Open media source")}
        </a>
      ) : (
        <p>{t("Media bytes are not embedded in this transcript.")}</p>
      )}
    </div>
  );
}
function composerIdentity(part: InputPart) {
  const ui = part.metadata?.harness_ui;
  const composer = object(ui) ? ui.composer : undefined;
  return typeof part.metadata?.source_id === "string" &&
    object(composer) &&
    typeof composer.index === "number" &&
    Number.isInteger(composer.index) &&
    composer.index >= 0
    ? `${part.metadata.source_id}:${composer.index}`
    : undefined;
}
function inputMessagePieces(parts: InputPart[], includeAttachments: boolean) {
  const seen = new Set<string>();
  const pieces: {
    text: string;
    inline: boolean;
    longText?: LongTextInput;
    textTarget?: DisplayContentTarget;
  }[] = [];
  for (const part of parts) {
    if (
      part.metadata?.display === false ||
      !["user", "media"].includes(part.kind)
    )
      continue;
    const composer = composerIdentity(part);
    const attachment = inputAttachment(part.metadata);
    const longText = inputLongText(part.metadata, attachment);
    let text = part.kind === "user" ? (part.text ?? "") : "";
    if (attachment) {
      if (!includeAttachments && !longText) continue;
      const identity = composer ?? attachment.attachment_id;
      if (seen.has(identity)) continue;
      seen.add(identity);
      text = longText ? "" : `[${attachment.name}]`;
    }
    if (text || longText || part.textTarget)
      pieces.push({
        text,
        inline: !!composer,
        longText,
        textTarget: attachment ? undefined : part.textTarget,
      });
  }
  return pieces;
}

// Composer parts are slices of one authored document, not paragraphs.
function inputPieceSeparator(pieces: { inline: boolean }[], index: number) {
  return index === 0 || (pieces[index - 1].inline && pieces[index].inline)
    ? ""
    : "\n\n";
}

function joinInputPieces(pieces: { text: string; inline: boolean }[]) {
  return pieces
    .map(({ text }, index) => inputPieceSeparator(pieces, index) + text)
    .join("");
}

function editContent(
  parts: InputPart[],
  allowDeferred = false,
): Pick<InlineEdit, "text" | "attachments"> | null {
  const attachments: InlineEdit["attachments"] = [];
  let text = "";
  const seen = new Set<string>();
  for (const part of parts) {
    if (part.metadata?.display === false) continue;
    const ui = part.metadata?.harness_ui;
    if (object(ui) && (ui.long_text || ui.long_text_skipped)) return null;
    const attachment = inputAttachment(part.metadata);
    if (attachment) {
      const id = composerIdentity(part) ?? attachment.attachment_id;
      if (seen.has(id)) continue;
      seen.add(id);
      attachments.push({ id, attachment, offset: text.length });
    } else if (
      part.kind === "user" &&
      (!part.text_truncated || (allowDeferred && part.textTarget))
    ) {
      text += part.text ?? "";
    } else {
      return null;
    }
  }
  return { text, attachments };
}

export function InputContent({
  parts,
  threadId,
  renderText,
  branchKey,
  inputPosition,
  timestamp,
  status,
}: {
  status?: string;
  timestamp?: string | number;
  branchKey?: string;
  inputPosition?: number;
  parts: InputPart[];
  threadId?: string;
  renderText: (text: string) => ReactNode;
}) {
  const { t } = useTranslation();
  const transport = useContext(TransportContext);
  const [expanded, setExpanded] = useState(false);
  const loadSavedText = useDisplayTextLoader();
  const [editLoad, setEditLoad] = useState<"idle" | "loading" | "error">(
    "idle",
  );
  const editRequest = useRef<AbortController>(undefined);
  useEffect(() => () => editRequest.current?.abort(), []);
  const contentId = useId();
  const guest = useGuestAccess();
  const canLink = useCanLinkThread();
  const childLabels = useContext(ChildInputLabels);
  const parentInput = parts.some(
    (part) => part.metadata?.["a13n.steering-source"] === "parent_agent",
  );
  const visible = parts.filter((part) => part.metadata?.display !== false);
  const seen = new Set<string>();
  const nonImageTargets: AttachmentPreviewTarget[] = [];
  const seenTargets = new Set<string>();
  if (threadId) {
    for (const part of visible) {
      const attachment = inputAttachment(part.metadata);
      if (!attachment || isInlineImageAttachment(attachment.media_type))
        continue;
      const identity = composerIdentity(part) ?? attachment.attachment_id;
      const targetKey = `retained:${threadId}:${attachment.attachment_id}`;
      if (seenTargets.has(targetKey)) continue;
      seenTargets.add(targetKey);
      const related = visible.filter(
        (item) =>
          (composerIdentity(item) ??
            inputAttachment(item.metadata)?.attachment_id) === identity,
      );
      nonImageTargets.push({
        kind: "retained",
        threadId,
        attachmentId: attachment.attachment_id,
        name: attachment.name,
        mediaType: attachment.media_type,
        size: attachment.size,
        source: attachment.source,
        related,
      });
    }
  }
  const [previewTargetKey, setPreviewTargetKey] = useState<string | null>(null);
  const activePreviewTarget = previewTargetKey
    ? (nonImageTargets.find(
        (item) => attachmentTargetIdentity(item) === previewTargetKey,
      ) ?? null)
    : null;
  const copyPieces = inputMessagePieces(parts, false);
  const copyText = joinInputPieces(
    copyPieces.filter((piece) => !piece.longText),
  );
  const longTexts = copyPieces.flatMap(({ longText }) =>
    longText ? [longText] : [],
  );
  const hasLongText = longTexts.length > 0;
  const oversized = longTexts.some(
    ({ attachment }) => attachment.size > TEXT_PREVIEW_LIMIT,
  );
  const hasTextRefs = copyPieces.some((piece) => piece.textTarget);
  const loadCopyText =
    hasLongText || hasTextRefs
      ? async (signal: AbortSignal) => {
          if (!transport || (hasLongText && (!threadId || oversized)))
            return null;
          return joinInputPieces(
            await Promise.all(
              copyPieces.map(async (piece) => ({
                inline: piece.inline,
                text: piece.longText
                  ? await loadLongText(
                      transport,
                      threadId!,
                      piece.longText.attachment.attachment_id,
                      signal,
                    )
                  : piece.textTarget
                    ? await loadSavedText(piece.textTarget)
                    : piece.text,
              })),
            ),
          );
        }
      : undefined;
  const actions = useContext(MessageBranches);
  const editor = actions?.editor;
  const identity =
    parts
      .map((part) => part.metadata?.source_id)
      .find(
        (value): value is string =>
          typeof value === "string" && value.startsWith("input_"),
      ) ?? branchKey;
  const edit =
    identity && editor?.draft?.identity === identity ? editor.draft : null;
  const register = editor?.register;
  const hasEdit = !!edit;
  useLayoutEffect(() => {
    if (hasEdit) return register?.(contentId);
  }, [contentId, hasEdit, register]);
  const editable =
    identity &&
    branchKey &&
    editor &&
    !editor.draft &&
    actions.editSource &&
    actions.points?.[branchKey]?.edit &&
    !actions.blocked &&
    !actions.pending
      ? editContent(parts, true)
      : null;

  const showActions =
    hasLongText ||
    hasTextRefs ||
    copyText.trim() ||
    timestamp != null ||
    editable;

  const source = visible
    .map((part) => threadMessage(part.metadata))
    .find(Boolean);
  const previewPieces =
    source && !expanded ? inputMessagePieces(parts, true) : [];
  const preview = hasLongText
    ? previewPieces.map((piece, index) => (
        <span key={piece.longText?.attachment.attachment_id ?? index}>
          {inputPieceSeparator(previewPieces, index)}
          {piece.longText ? (
            <LongTextTeaser input={piece.longText} threadId={threadId} />
          ) : (
            piece.text
          )}
        </span>
      ))
    : joinInputPieces(previewPieces).trim();
  const characterCount =
    hasLongText && longTexts.every((input) => input.characters !== undefined)
      ? longTexts.reduce((sum, input) => sum + (input.characters ?? 0), 0)
      : undefined;
  const body =
    (!source || expanded) &&
    visible.map((part, index) => {
      const attachment = inputAttachment(part.metadata);
      const longText = inputLongText(part.metadata, attachment);
      if (longText) {
        const identity =
          composerIdentity(part) ?? longText.attachment.attachment_id;
        if (seen.has(identity)) return null;
        seen.add(identity);
        const Component = source ? LongTextReader : LongTextDisclosure;
        return (
          <Component
            key={`${threadId}:${identity}`}
            threadId={threadId}
            input={longText}
            renderText={
              source || !composerIdentity(part) ? renderText : undefined
            }
            onOpenPreview={
              threadId
                ? () =>
                    setPreviewTargetKey(
                      `retained:${threadId}:${longText.attachment.attachment_id}`,
                    )
                : undefined
            }
          />
        );
      }
      if (attachment && threadId) {
        const identity = composerIdentity(part) ?? attachment.attachment_id;
        if (seen.has(identity)) return null;
        seen.add(identity);
        const related = visible.filter(
          (item) =>
            (composerIdentity(item) ??
              inputAttachment(item.metadata)?.attachment_id) === identity,
        );
        return (
          <Attachment
            key={`${threadId}:${identity}`}
            threadId={threadId}
            attachment={attachment}
            related={related}
            onOpenPreview={() =>
              setPreviewTargetKey(
                `retained:${threadId}:${attachment.attachment_id}`,
              )
            }
          />
        );
      }
      const text = part.text || "";
      if (part.textTarget && part.kind === "user")
        return (
          <SavedDisplayText
            key={index}
            target={part.textTarget}
            preview={text}
            render={renderText}
          />
        );
      if (part.kind !== "media" && !text) return null;
      const spans = retainedSkillSpans(text, part.metadata?.harness_ui);
      const points = [...text];
      let end = 0;
      const marked: ReactNode[] = [];
      for (const span of spans) {
        marked.push(points.slice(end, span.start).join(""));
        marked.push(
          <span
            key={span.start}
            className={skillStyles.chip}
            title={t("Skill: {{name}}", { name: span.name })}
            data-skill={span.name}
          >
            {skillDisplayName(span.name)}
          </span>,
        );
        end = span.end;
      }
      marked.push(points.slice(end).join(""));
      if ((composerIdentity(part) || spans.length) && part.kind !== "media")
        return (
          <span
            key={index}
            className={styles.inputText}
            data-dictation-human={source ? undefined : ""}
          >
            {marked}
          </span>
        );
      return part.kind === "media" ? (
        <Media key={index} part={part} />
      ) : (
        <div key={index} data-dictation-human={source ? undefined : ""}>
          {renderText(part.text || "")}
        </div>
      );
    });
  const sourceDisclosure = source && (
    <InputDisclosure
      expanded={expanded}
      contentId={contentId}
      label={expanded ? t("Show less") : t("Show message")}
      ariaLabel={hasLongText ? undefined : t("Message details")}
      preview={expanded ? undefined : preview}
      characters={expanded ? undefined : characterCount}
      longText={hasLongText}
      onToggle={() => setExpanded(!expanded)}
      prefetch={
        hasLongText
          ? () => {
              for (const input of longTexts)
                prefetchLongText(transport, threadId, input);
            }
          : undefined
      }
    />
  );
  if (edit && actions?.editor) {
    return (
      <MessageEditEditor
        {...actions.editor}
        draft={edit}
        active={actions.active}
        blocked={actions.blocked}
        pending={actions.pending}
        submit={actions.edit}
      />
    );
  }
  return (
    <div className={styles.userInput}>
      {(source || status || (body && body.some(Boolean))) && (
        <div
          className={`${styles.userMessage}${source ? ` ${styles.threadMessage}` : ""}${hasLongText ? ` ${styles.longTextMessage}` : ""}`}
        >
          {(source || status || childLabels || parentInput) && (
            <header>
              {(childLabels || parentInput) && (
                <span className={styles.inputAuthor}>
                  {parentInput ? t("Main agent") : t("User")}
                </span>
              )}
              {source && !canLink(source.id) ? (
                <span className={styles.threadSource}>
                  {t("From thread")} - {source.title || source.id}
                </span>
              ) : source ? (
                <Link
                  className={styles.threadSource}
                  to={`/threads/${encodeURIComponent(source.id)}`}
                  title={
                    source.title ? `${source.title} - ${source.id}` : source.id
                  }
                  aria-label={t("From thread {{name}}", {
                    name: source.title || source.id,
                  })}
                >
                  <Chats size={16} aria-hidden="true" />
                  <span className={styles.threadSourceLabel}>
                    {t("From thread")}
                  </span>
                  <span className={styles.threadSourceName}>
                    {source.title || source.id}
                  </span>
                  <ArrowUpRight size={12} aria-hidden="true" />
                </Link>
              ) : null}
              {status && (
                <span role="status" className={styles.inputStatus}>
                  {status}
                </span>
              )}
            </header>
          )}
          {hasLongText && sourceDisclosure}
          {source ? (
            <div id={contentId} hidden={!expanded}>
              {body}
            </div>
          ) : (
            body
          )}
          {!hasLongText && sourceDisclosure}
        </div>
      )}
      {(!source || expanded || hasLongText) && showActions && (
        <CopyMessage
          text={copyText}
          loadText={loadCopyText}
          unavailableMessage={
            oversized
              ? t(
                  "Message is too large to copy. Download it to get the full text.",
                )
              : t(
                  "Could not load the full message to copy. Try again or download it.",
                )
          }
          timestamp={timestamp}
          truncated={parts.some(
            (part) => part.text_truncated && !part.textTarget,
          )}
          action={
            actions &&
            branchKey !== undefined &&
            !source && (
              <MessageActionButton
                kind="edit"
                disabled={!editable || editLoad === "loading"}
                onClick={async () => {
                  if (!editable || !identity || !actions.editSource || !editor)
                    return;
                  const selection = {
                    turn_key: branchKey,
                    expected_source: actions.editSource,
                  };
                  if (!hasTextRefs) {
                    editor.setDraft({
                      ...editable,
                      identity,
                      inputPosition,
                      selection,
                    });
                    return;
                  }
                  const request = new AbortController();
                  editRequest.current = request;
                  setEditLoad("loading");
                  try {
                    const hydrated = await Promise.all(
                      parts.map(async (part) =>
                        part.textTarget && part.metadata?.display !== false
                          ? {
                              ...part,
                              text: await loadSavedText(part.textTarget),
                              text_truncated: false,
                            }
                          : part,
                      ),
                    );
                    if (request.signal.aborted) return;
                    const full = editContent(hydrated);
                    if (full)
                      editor.setDraft({
                        ...full,
                        identity,
                        inputPosition,
                        selection,
                      });
                    setEditLoad("idle");
                  } catch {
                    if (!request.signal.aborted) setEditLoad("error");
                  }
                }}
              />
            )
          }
        />
      )}
      {editLoad === "loading" && (
        <span role="status">{t("Loading message…")}</span>
      )}
      {editLoad === "error" && (
        <span role="status">{t("Could not load the full message.")}</span>
      )}
      {nonImageTargets.length > 0 && (
        <AttachmentPreviewSheet
          target={activePreviewTarget}
          items={nonImageTargets}
          onSelect={(next) =>
            setPreviewTargetKey(attachmentTargetIdentity(next))
          }
          onClose={() => setPreviewTargetKey(null)}
        />
      )}
    </div>
  );
}
