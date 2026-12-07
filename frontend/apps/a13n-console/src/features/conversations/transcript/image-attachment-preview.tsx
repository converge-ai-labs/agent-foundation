import { ImageIcon } from "@phosphor-icons/react";
import { ModalFrame } from "a13n-ui";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import styles from "./transcript.module.css";

export function ImageAttachmentPreview({
  file,
  label,
  children,
}: {
  file: File;
  label: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const [url, setUrl] = useState<string>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const source = URL.createObjectURL(file);
    setUrl(source);
    setFailed(false);
    return () => URL.revokeObjectURL(source);
  }, [file]);

  return (
    <ModalFrame
      title={label}
      closeLabel={t("Close")}
      size="xl"
      trigger={
        <button
          type="button"
          className={styles.attachmentPreview}
          aria-label={t("Preview {{name}}", { name: label })}
        >
          {failed ? (
            <ImageIcon size={16} aria-hidden="true" />
          ) : (
            <img
              src={url}
              alt=""
              className={styles.attachmentThumbnail}
              onError={() => setFailed(true)}
            />
          )}
          {children}
        </button>
      }
    >
      {failed ? (
        <p role="status">{t("This file could not be previewed.")}</p>
      ) : (
        <img
          src={url}
          alt={label}
          className="mx-auto max-h-[75dvh] max-w-full object-contain"
          onError={() => setFailed(true)}
        />
      )}
    </ModalFrame>
  );
}
