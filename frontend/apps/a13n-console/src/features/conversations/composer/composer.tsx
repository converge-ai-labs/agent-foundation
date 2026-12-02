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
import { AttachmentChip } from "../transcript/attachment";
import { AttachDialog } from "./attach-dialog";
import styles from "./composer.module.css";

/** What the composer attaches beside the text, and how its chip names it. */
interface Attachment {
  part: Schema["AssetPart"] | Schema["UrlPart"];
  label: string;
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
  /** When present, the attachment picker accepts only these image types. */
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
    { workspace } = useWorkspace();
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
  const [key, setKey] = useState(crypto.randomUUID()),
    [uploadFile, setUploadFile] = useState<{ file: File; key: string }>();
  const [attachmentError, setAttachmentError] = useState("");
  const changed = () => setKey(crypto.randomUUID());
  const upload = useMutation({
    mutationFn: async (selection: { file: File; key: string }) => {
      const upload = await createUpload(
        client,
        workspace.id,
        selection.file,
        selection.key,
      );
      // One asset per upload: repeating the call returns the asset it created.
      return data(
        await client.workspace(workspace.id).POST("/api/v1/assets", {
          body: { upload_id: upload.upload_id, name: upload.filename },
        }),
      );
    },
    onSuccess: (asset) => {
      attach({
        part: { type: "asset", asset_id: asset.id },
        label: asset.name,
      });
      setUploadFile(undefined);
    },
  });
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
      <fieldset disabled={disabled || busy} className={styles.fields}>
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
                key={index}
                label={attachment.label}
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
              setAttachmentError("");
              if (file && imageTypes) {
                if (attachments.length >= imageLimit) return;
                if (!imageTypes.includes(file.type)) {
                  setAttachmentError(t("Choose a supported image type."));
                  return;
                }
                if (file.size > 4 * 1024 * 1024) {
                  setAttachmentError(t("Each image must be at most 4 MiB."));
                  return;
                }
              }
              if (!file) {
                setUploadFile(undefined);
                return;
              }
              const selection = { file, key: crypto.randomUUID() };
              setUploadFile(selection);
              upload.mutate(selection);
            }}
            uploading={upload.isPending}
            uploadedFile={uploadFile?.file}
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
      <ErrorNotice error={mutation.error} />
      <ErrorNotice
        error={upload.error}
        retry={uploadFile ? () => upload.mutate(uploadFile) : undefined}
      />
    </form>
  );
}
