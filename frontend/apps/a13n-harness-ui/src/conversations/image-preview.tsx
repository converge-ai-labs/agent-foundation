import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
} from "react";
import { Button } from "a13n-ui";
import { Check, Copy } from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import type { Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { useReadRecovery } from "../shell/connection";
import { ImagePreview } from "../shell/image-preview";
import styles from "../shell/image-preview.module.css";
import { loadRetainedAttachment } from "./attachment-cache";
import { isInlineImageAttachment } from "./attachment-preview-policy";
import { imageClipboardPng } from "./clipboard-image";

export function RetainedImagePreview({
  threadId,
  attachment,
  close,
  actions,
}: {
  threadId: string;
  attachment: Schema<"ThreadAttachment">;
  close: () => void;
  actions?: ComponentProps<typeof ImagePreview>["actions"];
}) {
  const transport = useTransport();
  const [blob, setBlob] = useState<Blob>();
  const [error, setError] = useState<unknown>();
  const [attempt, setAttempt] = useState(0);
  useReadRecovery(
    error,
    () => setAttempt((value) => value + 1),
    `${threadId}:${attachment.attachment_id}`,
  );
  useEffect(() => {
    const controller = new AbortController();
    setBlob(undefined);
    setError(undefined);
    void loadRetainedAttachment(transport, threadId, attachment.attachment_id, {
      signal: controller.signal,
    })
      .then(({ blob }) => {
        if (!controller.signal.aborted) setBlob(blob);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure);
      });
    return () => controller.abort();
  }, [transport, threadId, attachment.attachment_id, attempt]);
  return (
    <AttachmentImagePreview
      blob={blob}
      mediaType={attachment.media_type}
      name={attachment.name}
      actions={actions}
      close={close}
      loading={!blob && !error}
      error={error}
      retry={() => setAttempt((value) => value + 1)}
    />
  );
}

export function AttachmentImagePreview({
  blob,
  mediaType,
  actions,
  ...props
}: Omit<
  ComponentProps<typeof ImagePreview>,
  "src" | "onImageLoad" | "feedback"
> & {
  blob?: Blob;
  mediaType?: string;
}) {
  const { t } = useTranslation();
  const [objectUrl, setObjectUrl] = useState<{ blob: Blob; url: string }>();
  const [image, setImage] = useState<HTMLImageElement>();
  const [copy, setCopy] = useState<"idle" | "copying" | "copied" | "error">(
    "idle",
  );
  const copyAttempt = useRef(0);
  useLayoutEffect(() => {
    // Invalidate the previous write at commit, before a pending promise can settle.
    copyAttempt.current++;
    setCopy("idle");
    setImage(undefined);
    const next = blob ? { blob, url: URL.createObjectURL(blob) } : undefined;
    setObjectUrl(next);
    return () => {
      copyAttempt.current++;
      if (next) URL.revokeObjectURL(next.url);
    };
  }, [blob]);
  useEffect(() => {
    if (copy !== "copied") return;
    const attempt = copyAttempt.current;
    const timer = setTimeout(() => {
      if (copyAttempt.current === attempt) setCopy("idle");
    }, 2000);
    return () => clearTimeout(timer);
  }, [copy]);
  const src = blob && objectUrl?.blob === blob ? objectUrl.url : undefined;
  const label = copy === "copied" ? t("Copied") : t("Copy image");
  return (
    <ImagePreview
      {...props}
      src={src}
      onImageLoad={setImage}
      actions={
        <>
          {actions}
          <span className="sr-only" role="status">
            {copy === "copied" ? t("Copied to clipboard") : ""}
          </span>
          {blob && isInlineImageAttachment(mediaType) && (
            <Button
              variant="ghost"
              size="sm"
              aria-label={label}
              disabled={!image || image.src !== src || copy === "copying"}
              onClick={() => {
                if (!image) return;
                const attempt = ++copyAttempt.current;
                const finish = (state: "copied" | "error") => {
                  if (copyAttempt.current === attempt) setCopy(state);
                };
                setCopy("copying");
                try {
                  if (
                    !navigator.clipboard?.write ||
                    typeof ClipboardItem === "undefined"
                  )
                    throw new Error("Clipboard unavailable");
                  const png = imageClipboardPng(blob, image);
                  void png.catch(() => {}); // Construction may throw before write starts.
                  void navigator.clipboard
                    .write([new ClipboardItem({ "image/png": png })])
                    .then(
                      () => finish("copied"),
                      () => finish("error"),
                    );
                } catch {
                  finish("error");
                }
              }}
            >
              {copy === "copied" ? <Check /> : <Copy />}
              <span className={styles.actionLabel}>{label}</span>
            </Button>
          )}
        </>
      }
      feedback={
        copy === "error" ? (
          <small role="alert">
            {t("Couldn't copy the image. Download it instead.")}
          </small>
        ) : undefined
      }
    />
  );
}
