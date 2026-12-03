import { Button, Textarea } from "a13n-ui";
import { useMutation } from "@tanstack/react-query";
import { ArrowUpIcon, SquareIcon, XIcon } from "@phosphor-icons/react";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useClient } from "../../../auth/context";
import { useWorkspace } from "../../../layout/workspace";
import {
  data,
  uploadFile as createUpload,
  type Schema,
} from "../../../shared/api";
import { ErrorNotice } from "../../../shared/feedback";
import { previewFormat } from "../files/preview-data";
import { AttachmentChip } from "../transcript/attachment";
import { AttachDialog } from "./attach-dialog";
import styles from "./composer.module.css";

/** What the composer attaches beside the text, and how its chip names it. */
interface Attachment {
  part: Schema["AssetPart"] | Schema["UrlPart"];
  label: string;
  image?: File;
}

type UploadSelection = { file: File; key: string };

function clipboardImages(data: DataTransfer) {
  const images = Array.from(data.files).filter((file) =>
    file.type.startsWith("image/"),
  );
  if (images.length) return images;
  return Array.from(data.items).flatMap((item) => {
    const file =
      item.kind === "file" &&
      item.type.startsWith("image/") &&
      item.getAsFile();
    return file ? [file] : [];
  });
}

/**
 * The composer floats over the end of the transcript: a borderless text area,
 * the attachment and option affordances at the left, and send controls at the
 * right. The round send button's label always names the action it performs.
 */
export function Composer({
  initial,
  submit,
  label,
  placeholder,
  disabled = false,
  submitDisabled = false,
  submitIcon,
  onEmptySubmit,
  agentName,
  textInput = true,
  attachmentsEnabled = true,
  imageTypes,
  imageLimit = 0,
  options,
  reference,
  primaryAction,
  stop,
  stopping = false,
}: {
  /** A message to start from, such as one being submitted again. */
  initial?: Schema["MessagePayload"];
  /** Return false when a cancelled submission should keep the draft. */
  submit: (
    input: Schema["MessagePayload"],
    key: string,
  ) => Promise<void | false>;
  /** Names the action: Send, Add guidance, Send message. */
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  /** Block sending while keeping configuration controls available for correction. */
  submitDisabled?: boolean;
  submitIcon?: ReactNode;
  onEmptySubmit?: () => void;
  agentName?: string;
  textInput?: boolean;
  attachmentsEnabled?: boolean;
  /** When present, uploads accept only these image types. */
  imageTypes?: readonly string[];
  imageLimit?: number;
  /** Option chips shown beside the attachment control. */
  options?: ReactNode;
  reference?: ReactNode;
  /** Replaces the primary button while keyboard submission still sends a draft. */
  primaryAction?: {
    label: string;
    icon: ReactNode;
    onClick: () => void;
    disabled?: boolean;
  };
  /** Interrupts the active run; the empty-draft send button becomes Stop. */
  stop?: () => void;
  stopping?: boolean;
}) {
  const { t } = useTranslation(),
    client = useClient(),
    { workspace, can } = useWorkspace();
  const [text, setText] = useState(
    initial?.content
      .flatMap((part) => (part.type === "text" ? [part.text] : []))
      .join("\n\n") ?? "",
  );
  const messageInput = useRef<HTMLTextAreaElement>(null);
  const form = useRef<HTMLFormElement>(null);
  useLayoutEffect(() => {
    const input = messageInput.current;
    if (!input) return;
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 240)}px`;
    // A message that still fits has nothing to scroll, whatever the rounding.
    input.style.overflowY = input.scrollHeight > 240 ? "auto" : "hidden";
  }, [text, textInput]);
  const [draftAttachments, setAttachments] = useState<Attachment[]>(
    initial?.content.flatMap((part): Attachment[] =>
      part.type === "asset"
        ? [{ part, label: part.asset_id }]
        : part.type === "url"
          ? [{ part, label: part.url }]
          : [],
    ) ?? [],
  );
  const attachments = attachmentsEnabled
    ? imageTypes
      ? draftAttachments.filter(({ part }) => part.type === "asset")
      : draftAttachments
    : [];
  const [structuredDraft, setStructured] = useState(() => {
    const json = initial?.content.find(
      (part): part is Schema["JsonPart"] => part.type === "json",
    );
    return json ? JSON.stringify(json.value, null, 2) : "";
  });
  const structured = attachmentsEnabled && !imageTypes ? structuredDraft : "";
  const [key, setKey] = useState(crypto.randomUUID());
  const [pendingUploads, setPendingUploads] = useState<UploadSelection[]>([]);
  const [attachmentError, setAttachmentError] = useState("");
  const changed = () => setKey(crypto.randomUUID());
  const upload = useMutation({
    mutationFn: async (selections: UploadSelection[]) => {
      for (const [index, { file, key }] of selections.entries()) {
        // Retrying starts at the failed file and reuses its upload key.
        setPendingUploads(selections.slice(index));
        const uploaded = await createUpload(client, workspace.id, file, key);
        const asset = data(
          await client.workspace(workspace.id).POST("/api/v1/assets", {
            body: { upload_id: uploaded.upload_id, name: uploaded.filename },
          }),
        );
        attach({
          part: { type: "asset", asset_id: asset.id },
          label: asset.name,
          image:
            previewFormat({ name: file.name, content_type: file.type })
              ?.kind === "image"
              ? file
              : undefined,
        });
      }
      setPendingUploads([]);
    },
  });
  function uploadFiles(selections: UploadSelection[]) {
    if (!canUpload) return;
    setAttachmentError("");
    if (imageTypes) {
      if (attachments.length + selections.length > imageLimit) {
        setAttachmentError(
          t("Image limit per message: {{limit}}.", { limit: imageLimit }),
        );
        return;
      }
      if (selections.some(({ file }) => !imageTypes.includes(file.type))) {
        setAttachmentError(t("Choose a supported image type."));
        return;
      }
      if (selections.some(({ file }) => file.size > 4 * 1024 * 1024)) {
        setAttachmentError(t("Each image must be at most 4 MiB."));
        return;
      }
    }
    upload.mutate(selections);
  }
  const mutation = useMutation({
    mutationFn: async () => {
      let structuredContent: Schema["JsonValue"] | undefined;
      if (structured.trim()) {
        try {
          structuredContent = JSON.parse(structured);
        } catch {
          throw new Error(t("Structured input must be valid JSON."));
        }
      }
      if (
        !text.trim() &&
        !attachments.length &&
        structuredContent === undefined
      )
        throw new Error(t("Write a message or attach content first."));
      return await submit(
        {
          content: [
            ...(text.trim() ? [{ type: "text" as const, text }] : []),
            ...attachments.map((attachment) => attachment.part),
            ...(structuredContent === undefined
              ? []
              : [{ type: "json" as const, value: structuredContent }]),
          ],
        },
        key,
      );
    },
    onSuccess: (submitted) => {
      if (submitted === false) return;
      setText("");
      setAttachmentError("");
      setPendingUploads([]);
      upload.reset();
      if (attachmentsEnabled) {
        setAttachments([]);
        setStructured("");
      }
      changed();
    },
  });
  function attach(attachment: Attachment) {
    setAttachments((previous) => [...previous, attachment]);
    changed();
  }
  const busy = mutation.isPending || upload.isPending;
  const canUpload = attachmentsEnabled && can("run") && !disabled && !busy;
  const action = label ?? t("Send");
  const empty =
    (!textInput || !text.trim()) && !attachments.length && !structured.trim();
  // A run in flight and nothing to say: the one round button stops it instead.
  const stopMode = !!stop && empty;
  return (
    <form
      ref={form}
      className={styles.composer}
      onSubmit={(event) => {
        event.preventDefault();
        if (disabled || submitDisabled || busy) return;
        if (empty && onEmptySubmit) onEmptySubmit();
        else if (!empty || !primaryAction) mutation.mutate();
      }}
    >
      <fieldset
        disabled={disabled || mutation.isPending}
        className={styles.fields}
      >
        {reference}
        {textInput && (
          <Textarea
            ref={messageInput}
            rows={1}
            unstyled
            className={styles.messageInput}
            aria-label={t("Message")}
            aria-keyshortcuts="Meta+Enter Control+Enter"
            placeholder={
              placeholder ??
              (agentName
                ? t("Message {{agent}}…", { agent: agentName })
                : t("Message your agent…"))
            }
            value={text}
            onChange={(event) => {
              setText(event.target.value);
              changed();
            }}
            onPaste={(event) => {
              if (!canUpload) return;
              const images = clipboardImages(event.clipboardData);
              if (!images.length) return;
              // Let the textarea insert any accompanying plain text at the caret.
              if (!event.clipboardData.getData("text/plain"))
                event.preventDefault();
              uploadFiles(
                images.map((file) => ({ file, key: crypto.randomUUID() })),
              );
            }}
            onKeyDown={(event) => {
              if (
                event.nativeEvent.isComposing ||
                event.nativeEvent.keyCode === 229
              )
                return;
              if (event.key === "Escape" && stopMode) {
                event.preventDefault();
                stop?.();
                return;
              }
              if (
                event.key !== "Enter" ||
                !(event.metaKey || event.ctrlKey) ||
                event.shiftKey ||
                event.altKey
              )
                return;
              event.preventDefault();
              if (!busy && !disabled) event.currentTarget.form?.requestSubmit();
            }}
          />
        )}
        {!!attachments.length && (
          <div className={styles.attachments}>
            {attachments.map((attachment, index) => (
              <AttachmentChip
                key={
                  attachment.image && attachment.part.type === "asset"
                    ? attachment.part.asset_id
                    : index
                }
                label={attachment.label}
                image={attachment.image}
                actions={
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={t("Remove attachment")}
                    title={t("Remove attachment")}
                    onClick={() => {
                      setAttachments((previous) =>
                        previous.filter((_, position) => position !== index),
                      );
                      changed();
                    }}
                  >
                    <XIcon size={12} />
                  </Button>
                }
              />
            ))}
          </div>
        )}
        <div className={styles.tools}>
          <AttachDialog
            disabled={disabled || !attachmentsEnabled}
            imageTypes={imageTypes}
            imageLimit={imageLimit}
            selectionDisabled={
              busy || (!!imageTypes && attachments.length >= imageLimit)
            }
            error={attachmentError}
            structured={structured}
            onStructuredChange={(value) => {
              setStructured(value);
              changed();
            }}
            onAttach={attach}
            onUpload={(file) => {
              if (file) uploadFiles([{ file, key: crypto.randomUUID() }]);
              else {
                setPendingUploads([]);
                setAttachmentError("");
                upload.reset();
              }
            }}
            uploading={upload.isPending}
            uploadedFile={pendingUploads[0]?.file}
          />
          {options}
        </div>
      </fieldset>
      {(textInput || stopMode || submitIcon || primaryAction) && (
        <div className={styles.send}>
          {(textInput || stopMode) && (
            <span className={styles.hint}>
              {stopMode ? t("Esc stops") : t("⌘ / Ctrl + Enter to send")}
            </span>
          )}
          {stopMode ? (
            <Button
              type="button"
              size="icon-sm"
              variant="default"
              className={styles.sendButton}
              aria-label={t("Stop")}
              title={t("Stop")}
              loading={stopping}
              onClick={stop}
            >
              <SquareIcon size={12} weight="fill" />
            </Button>
          ) : primaryAction ? (
            <Button
              type="button"
              size="icon-sm"
              variant="default"
              className={styles.sendButton}
              aria-label={primaryAction.label}
              title={primaryAction.label}
              disabled={disabled || primaryAction.disabled}
              onClick={primaryAction.onClick}
            >
              {primaryAction.icon}
            </Button>
          ) : (
            <Button
              type="submit"
              size="icon-sm"
              variant="default"
              className={styles.sendButton}
              aria-label={action}
              title={action}
              disabled={
                (empty && !onEmptySubmit) || disabled || submitDisabled || busy
              }
              loading={mutation.isPending && !submitIcon}
            >
              {submitIcon ?? <ArrowUpIcon size={15} />}
            </Button>
          )}
        </div>
      )}
      {attachmentError && (
        <p role="alert" className="text-sm text-destructive">
          {attachmentError}
        </p>
      )}
      <ErrorNotice error={mutation.error} />
      <ErrorNotice
        error={upload.error}
        retry={
          pendingUploads.length ? () => uploadFiles(pendingUploads) : undefined
        }
      />
    </form>
  );
}
