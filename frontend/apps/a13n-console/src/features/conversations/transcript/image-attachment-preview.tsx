import { ModalFrame, Tooltip, TooltipPopup, TooltipTrigger } from "a13n-ui";
import { useCallback, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";

export function ImageAttachmentPreview({
  file,
  label,
  trigger,
}: {
  file: File;
  label: string;
  trigger: ReactElement;
}) {
  const { t } = useTranslation();
  return (
    <Tooltip>
      <ModalFrame
        title={label}
        closeLabel={t("Close")}
        size="xl"
        trigger={<TooltipTrigger render={trigger} />}
      >
        <LocalImage
          file={file}
          label={label}
          className="mx-auto max-h-[75dvh] max-w-full object-contain"
        />
      </ModalFrame>
      <TooltipPopup className="bg-popover p-1 text-popover-foreground dark:bg-popover">
        <LocalImage
          file={file}
          label={label}
          className="max-h-[min(16rem,45dvh)] max-w-full rounded-lg object-contain"
        />
      </TooltipPopup>
    </Tooltip>
  );
}

function LocalImage({
  file,
  label,
  className,
}: {
  file: File;
  label: string;
  className: string;
}) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  const show = useCallback(
    (image: HTMLImageElement | null) => {
      if (!image) return;
      const url = URL.createObjectURL(file);
      image.src = url;
      return () => URL.revokeObjectURL(url);
    },
    [file],
  );
  return failed ? (
    <p role="status">{t("This file could not be previewed.")}</p>
  ) : (
    <img
      ref={show}
      alt={label}
      className={className}
      onError={() => setFailed(true)}
    />
  );
}
